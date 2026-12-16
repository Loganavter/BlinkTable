#version 440

layout(std140, binding = 0) uniform UBuf
{
    mat4 mvp;
    vec2 resolution;
    float positionPx;
    float halfThicknessPx;
    vec4 color;
    // Widget-px AABB of the letterbox *after* zoom/pan. Discard outside so the
    // line tracks the image without QRhi scissor Y-flip (live canvas and
    // magnifier disagree on content scissor; see DividerPass).
    vec4 clipRectPx;
    int isHorizontal;
};

layout(location = 0) in vec2 vTexCoord;
layout(location = 0) out vec4 fragColor;

void main()
{
    vec2 fragPx = vTexCoord * resolution;
    // One output pixel in the logical coordinate space of fragPx (handles
    // DPR > 1, where a fragment step is 1/dpr logical px).
    float pixelPx = max(max(fwidth(fragPx.x), fwidth(fragPx.y)), 1e-6);
    if (fragPx.x < clipRectPx.x || fragPx.y < clipRectPx.y
        || fragPx.x > clipRectPx.x + clipRectPx.z
        || fragPx.y > clipRectPx.y + clipRectPx.w)
        discard;
    float coord = isHorizontal != 0 ? fragPx.y : fragPx.x;
    float halfThickness = max(0.0, halfThicknessPx);
    float dist = abs(coord - positionPx);
    if (halfThickness >= 0.5) {
        // >= 1 logical px: solid core, same crisp edge as before.
        if (dist > halfThickness)
            discard;
        fragColor = color;
        return;
    }
    // Sub-pixel stroke (zoomed out): integrate the content-space line's
    // box coverage over one output pixel so the divider fades with the image
    // instead of snapping to a screen-constant 1px hairline.
    float lo = max(positionPx - halfThickness, coord - 0.5 * pixelPx);
    float hi = min(positionPx + halfThickness, coord + 0.5 * pixelPx);
    float coverage = clamp((hi - lo) / pixelPx, 0.0, 1.0);
    if (coverage <= 0.0)
        discard;
    fragColor = vec4(color.rgb, color.a * coverage);
}
