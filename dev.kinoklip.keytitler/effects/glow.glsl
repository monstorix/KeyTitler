// 字幕外发光 — 按透明度在四周扩散出一圈可着色的光晕。
//
// 需要画面外的空间，所以 plugin.json 里给了 padding_px；uScale 把镜头像素换算成画面像素。
// 两圈采样（16 + 16）在 1080p 上开销很小，比高斯模糊省。
vec4 effect(vec2 uv)
{
    vec4 c = texture(uTex, uv);

    vec2 r = vec2(max(u_radius, 0.0) * uScale) / max(uResolution, vec2(1.0));
    float w = clamp(u_falloff / 100.0, 0.0, 1.0);

    vec4 sum = vec4(0.0);
    float total = 0.0;
    for (int i = 0; i < 16; ++i) {
        float ang = (float(i) + 0.5) * 0.39269908; // 2 * pi / 16
        vec2 dir = vec2(cos(ang), sin(ang));
        sum += texture(uTex, uv + dir * r * 0.45) * 1.0;
        sum += texture(uTex, uv + dir * r) * w;
        total += 1.0 + w;
    }
    sum /= max(total, 1.0);

    float k = clamp(u_amount / 100.0, 0.0, 2.0);
    float halo = sum.a * k * u_tint.a;
    float a = min(1.0, c.a + halo);
    vec3 rgb = min(c.rgb + u_tint.rgb * halo, vec3(a));
    return vec4(rgb, a);
}
