// 字幕渐变填充 — 只在不透明处换色，按 alpha 保留文字形状。
//
// 因为要看 alpha，所以用 main 入口而不是 color 入口。返回预乘 RGBA。
vec4 effect(vec2 uv)
{
    vec4 c = texture(uTex, uv);

    float ang = radians(u_angle);
    vec2 dir = vec2(cos(ang), sin(ang));
    float t = clamp(dot(uv - vec2(0.5), dir) + 0.5, 0.0, 1.0);
    vec3 g = mix(u_color1.rgb, u_color2.rgb, t);

    float k = clamp(u_amount / 100.0, 0.0, 1.0);
    vec3 rgb = c.rgb * (1.0 - k) + g * c.a * k;
    return vec4(min(rgb, vec3(c.a)), c.a);
}
