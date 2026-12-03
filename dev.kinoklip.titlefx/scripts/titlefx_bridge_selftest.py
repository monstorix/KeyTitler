# SPDX-License-Identifier: GPL-3.0-or-later
"""假桥集成自检：不启动 Kinoklip，用假命令层跑一遍“生成”全流程。

    python3 scripts/titlefx_bridge_selftest.py

它检查的是我们发给命令层的**参数名与顺序**、车道分配、安全检查与状态文件，
把“参数名拼错、调了不存在的命令”这类错误在本机拦住（真正的渲染仍要在 Kinoklip 里看）。
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import titlefx_lib as fx

KNOWN_COMMANDS = {
    "project.info", "track.list", "track.add", "clip.list", "clip.move", "clip.trim",
    "clip.delete", "title.add", "title.set", "title.layer_list", "title.layer_add",
    "title.layer_move", "keyframe.set", "effect.add", "effect.set", "effect.stack",
    "media.list", "marker.list",
}


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.tracks = [{"track": "V1", "type": "video"}, {"track": "V2", "type": "video"}]
        self.clips = {}
        self.layers = {}
        self.next_id = 100
        self.assigned = []

    def log(self, *parts):
        pass

    def videos(self):
        return [t for t in self.tracks if t["type"] == "video"]

    def call(self, command, args=None):
        args = dict(args or {})
        self.calls.append((command, args))
        if command not in KNOWN_COMMANDS:
            raise AssertionError("unknown command %r" % command)
        if command == "project.info":
            return {"fps": 25.0, "width": 1920, "height": 1080, "path": "/tmp/demo.kkproj"}
        if command == "track.list":
            return {"tracks": [dict(t) for t in self.tracks]}
        if command == "track.add":
            self.tracks.append({"track": "V%d" % (len(self.videos()) + 1), "type": "video"})
            return {}
        if command == "clip.list":
            return {"clips": self.clips.get(args.get("track"), [])}
        if command == "title.add":
            self.next_id += 1
            self.assigned.append(self.next_id)
            self.layers[self.next_id] = [{"index": 0, "kind": "text"}]
            return {"clip": {"id": self.next_id, "track": args["track"],
                             "start": args["at"], "duration": args["duration"]}}
        if command == "title.layer_add":
            layers = self.layers.setdefault(args["clip"], [{"index": 0, "kind": "text"}])
            index = len(layers)
            layers.append({"index": index, "kind": args.get("kind", "text")})
            return {"layer": index}
        if command == "title.layer_list":
            return {"layers": [dict(item) for item in
                               self.layers.get(args["clip"], [{"index": 0, "kind": "text"}])]}
        if command == "title.layer_move":
            layers = self.layers.get(args["clip"], [])
            ids = [item["index"] for item in layers]
            if args["layer"] not in ids:
                return {}
            index = ids.index(args["layer"])
            target = max(0, min(len(layers) - 1, index + int(args.get("by") or 0)))
            layers.insert(target, layers.pop(index))
            for position, item in enumerate(layers):
                item["index"] = position
            return {}
        return {}

    def emitted(self, command):
        return [args for name, args in self.calls if name == command]


FAILED = []


def check(name, condition, detail=""):
    if condition:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILED.append(name)


def main():
    fake = FakeBridge()
    fx.bridge = lambda: fake
    saved_config, saved_state = fx.CONFIG_FILE, fx.STATE_FILE
    fx.CONFIG_FILE = "/tmp/titlefx_bridge_selftest.config.json"
    fx.STATE_FILE = "/tmp/titlefx_bridge_selftest.state.json"
    for path in (fx.CONFIG_FILE, fx.STATE_FILE):
        if os.path.isfile(path):
            os.unlink(path)
    with open(fx.CONFIG_FILE, "w", encoding="utf-8") as fh:
        json.dump({"lanes": 2, "batch": 10, "style": "broadcast"}, fh)

    cfg = fx.load_config()
    cues = [
        fx.Cue("第一句字幕", 25, 50),
        fx.Cue("与第一句重叠的第二句", 40, 70),
        fx.Cue("第三句", 100, 140),
    ]
    try:
        result = fx.build(cues, cfg)
        print("车道：", [(c.track, c.start, c.end) for c in cues])

        check("没有新建轨道（已有 2 条）", not result["created_tracks"], result)
        check("生成 3 条", result["emitted"] == 3, result)
        adds = fake.emitted("title.add")
        check("title.add 3 次", len(adds) == 3, adds)
        check("参数名齐全", all({"preset", "track", "at", "duration", "text", "set"} <= set(a)
                               for a in adds), adds)
        check("重叠句分到不同轨道", adds[0]["track"] != adds[1]["track"],
              [a["track"] for a in adds])
        check("set 里有字号", any(v.startswith("size=") for v in adds[0]["set"]), adds[0]["set"])
        check("set 带组位置", any(v == "textPosY=0.08" for v in adds[0]["set"]), adds[0]["set"])
        check("静态样式不打关键帧", not fake.emitted("keyframe.set"),
              fake.emitted("keyframe.set"))
        check("样式没有特效时不加特效", not fake.emitted("effect.add"), fake.emitted("effect.add"))

        state = fx.load_state()
        check("状态记了 3 条", len(state["cues"]) == 3, state)

        # 第二次运行：幂等（同样的 cue 再排一次，仍然走同一批轨道）
        fake.calls.clear()
        result2 = fx.build([fx.Cue("第一句字幕", 25, 50)], cfg)
        check("重跑可执行", result2["emitted"] == 1, result2)
        check("重跑仍用第一道", fake.emitted("title.add")[0]["track"] == "V1",
              fake.emitted("title.add")[0]["track"])

        # v2 animation：与打轴台逐条发布同一套关键帧语义（基础层 + 层属性）
        animated = dict(fx.load_style("broadcast"), animation="fade")
        fake.calls.clear()
        fx.build([fx.Cue("淡入句", 300, 340)], cfg, style=animated)
        keys = fake.emitted("keyframe.set")
        check("按 animation 打淡入关键帧",
              any(k["param"] == "layerOpacity" and k["value"] == "0" for k in keys), keys)
        check("动画关键帧落在基础层", all(k.get("layer") == 0 for k in keys), keys)
        check("关键帧时间在剪辑内", all(300 <= k["at"] <= 339 for k in keys), keys)
        check("关键帧用 clip id", all(k["clip"] in set(fake.assigned) for k in keys),
              [k["clip"] for k in keys])

        # v2 底板：按 clip 的 elements 加形状层，并压回文字下面
        newsbar = fx.load_style("newsbar")
        check("模板可当样式加载", newsbar.get("id") == "newsbar", newsbar.get("id"))
        fake.calls.clear()
        fx.build([fx.Cue("底板句", 400, 440)], cfg, style=newsbar)
        layer_adds = fake.emitted("title.layer_add")
        check("按 v2 加底板形状层",
              bool(layer_adds) and layer_adds[0].get("kind") == "shape"
              and "shapeWidth=1500" in layer_adds[0].get("set", []), layer_adds)
        moves = fake.emitted("title.layer_move")
        check("底板压回最底", bool(moves) and moves[0].get("by") == -1, moves)

        # 带特效的样式
        style = fx.load_style("variety")
        check("variety 有特效栈", len(style.get("effects") or []) == 2, style.get("effects"))
        fake.calls.clear()
        fx.build([fx.Cue("特效句", 200, 240)], cfg, style=style)
        types = [a["type"] for a in fake.emitted("effect.add")]
        check("特效按样式下发", types == ["plugin:dev.kinoklip.titlefx/gradient_fill",
                                     "plugin:dev.kinoklip.titlefx/glow"], types)
        check("特效参数是 set 列表",
              all(isinstance(v, list) and v for v in
                  [a.get("set") for a in fake.emitted("effect.add")]), fake.emitted("effect.add"))

        # 状态为空时，QC/导出退回扫描轨道上的 Title（预设手动做的那几条）
        fx.save_state({"version": 1, "cues": []})
        fake.clips = {"V1": [{"id": 777, "start": 0, "duration": 25, "kind": "title"}]}
        found, scope = fx.collect_entries(fx.load_state(), cfg)
        check("无状态时扫描轨道", len(found) == 1 and found[0][1]["id"] == 777, (found, scope))
        check("来源说明写清楚", "Title" in scope, scope)

        # rebuild：只删自己记录过的、还在目标轨道上的
        fx.save_state({"version": 1, "cues": [
            {"clip": 555, "track": "V1", "start": 10, "end": 20, "text": "旧"},
            {"clip": 556, "track": "V9", "start": 10, "end": 20, "text": "别处"},
        ]})
        fake.clips = {"V1": [{"id": 555, "start": 10, "duration": 10, "kind": "title"}]}
        fake.calls.clear()
        rebuild_cfg = dict(cfg)
        rebuild_cfg["rebuild"] = True
        result3 = fx.build([fx.Cue("重建这一条", 600, 620)], rebuild_cfg)
        deletes = fake.emitted("clip.delete")
        check("rebuild 删了旧字幕", result3["removed"] == 1 and deletes == [{"clip": ["555"]}],
              (result3.get("removed"), deletes))
        check("rebuild 只动目标轨道", all("556" not in (d.get("clip") or []) for d in deletes), deletes)

        # 冲突保护：目标轨道上已有别的剪辑
        fake.clips = {"V1": [{"id": 1, "start": 300, "duration": 10, "kind": "media"}]}
        try:
            fx.build([fx.Cue("压到素材上", 305, 320)], cfg)
            check("压到素材上要被拒绝", False, "没有报错")
        except fx.Abort as error:
            check("压到素材上要被拒绝", "重叠" in str(error), str(error))
    finally:
        for path in (fx.CONFIG_FILE, fx.STATE_FILE):
            if os.path.isfile(path):
                os.unlink(path)
        fx.CONFIG_FILE, fx.STATE_FILE = saved_config, saved_state

    print("")
    if FAILED:
        print("%d 项未通过：%s" % (len(FAILED), ", ".join(FAILED)))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
