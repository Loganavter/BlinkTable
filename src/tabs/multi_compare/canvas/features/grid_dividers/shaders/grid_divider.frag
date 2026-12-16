#version 440

layout(std140, binding = 0) uniform UBuf
{
    mat4 mvp;
    // Divider rect as pre-clip NDC bounds (x0, y0, x1, y1). The fragment
    // shader evaluates box coverage against these bounds so sub-pixel gaps
    // (zoomed-out composition) fade with the image instead of snapping to a
    // screen-constant pixel; the alpha blend is already enabled on the shell.
    vec4 rectNdc;
    vec4 color;
};

layout(location = 0) in vec2 vTexCoord;
layout(location = 0) out vec4 fragColor;

void main()
{
    // Fullscreen-quad texcoord (0,0) rides the top-left corner (-1,+1) and
    // (1,1) the bottom-right one (see engine.overlay.FULLSCREEN_VERTICES),
    // so this NDC reconstruction is backend-independent: the clip-space
    // correction matrix applies identically to the old NDC vertex quads.
    vec2 ndc = vec2(vTexCoord.x * 2.0 - 1.0, 1.0 - vTexCoord.y * 2.0);
    vec2 pixelNdc = max(vec2(fwidth(ndc.x), fwidth(ndc.y)), vec2(1e-6));
    float overlapX = max(
        0.0,
        min(ndc.x + 0.5 * pixelNdc.x, rectNdc.z)
            - max(ndc.x - 0.5 * pixelNdc.x, rectNdc.x)
    );
    float overlapY = max(
        0.0,
        min(ndc.y + 0.5 * pixelNdc.y, rectNdc.w)
            - max(ndc.y - 0.5 * pixelNdc.y, rectNdc.y)
    );
    float coverage = clamp(overlapX / pixelNdc.x, 0.0, 1.0)
        * clamp(overlapY / pixelNdc.y, 0.0, 1.0);
    if (coverage <= 0.0)
        discard;
    fragColor = vec4(color.rgb, color.a * coverage);
}
