// 字幕故障 — 按条带与帧号产生横向错位和红蓝分离。
//
// 随机数只用 Kinoklip 提供的 hash01，种子 = 条带号 + 帧号，所以导出可复现。
vec4 effect(vec2 uv)
{
    float speed = max(u_speed, 0.0) / max(uFps, 1.0);
    uint seed = uint(max(floor(uFrame * speed), 0.0));
    float bandPx = max(u_bandHeight * uScale, 1.0);
    float band = floor(uv.y / max(bandPx / max(uResolution.y, 1.0), 0.0001));

    float n = hash01(uint(band) * 131u + seed * 7919u + 17u);
    float hit = step(1.0 - clamp(u_density / 100.0, 0.0, 1.0), n);
    float amp = (u_amount / 100.0) * 0.05 * hit;

    vec2 shift = vec2((n - 0.5) * 2.0 * amp, 0.0);
    float split = (u_split / 100.0) * 0.004 * hit;

    vec4 mid = texture(uTex, uv + shift);
    float r = texture(uTex, uv + shift + vec2(split, 0.0)).r;
    float b = texture(uTex, uv + shift - vec2(split, 0.0)).b;

    vec4 outColor = vec4(r, mid.g, b, mid.a);
    outColor.rgb = min(outColor.rgb, vec3(outColor.a));
    return outColor;
}
