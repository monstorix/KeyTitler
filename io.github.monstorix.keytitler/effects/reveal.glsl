// 字幕扫显 — 沿一个方向推开画面，软边可调，边缘可带一条亮边。
//
// 用法：把 position 从 0 关键帧到 1 就是擦除/打字机；反向关键帧就是收回。
// uv 的 (0,0) 在左上，y 向下；返回预乘 RGBA。
vec4 effect(vec2 uv)
{
    vec4 c = texture(uTex, uv);

    float d = uv.x;
    if (u_direction == 1)
        d = 1.0 - uv.x;
    else if (u_direction == 2)
        d = 1.0 - uv.y;
    else if (u_direction == 3)
        d = uv.y;

    float p = clamp(u_position, 0.0, 1.0);
    float s = max(u_softness, 0.001);
    // 把 0..1 映射到 -s .. 1+s，这样 0 与 1 时整幅画面完全遮住 / 完全露出，不会在边上留半透明带。
    float edge = p * (1.0 + 2.0 * s) - s;
    float mask = 1.0 - smoothstep(edge - s, edge + s, d);

    float rim = 0.0;
    if (u_rim > 0.0)
        rim = exp(-abs(d - edge) / s) * (u_rim / 100.0);

    float a = min(1.0, c.a * mask + rim * c.a);
    vec3 rgb = min(c.rgb * mask + vec3(rim) * c.a, vec3(a));
    return vec4(rgb, a);
}
