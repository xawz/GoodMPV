#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 videoRect;
    vec2 viewportSize;
    float cornerRadius;
} ubuf;
layout(binding = 1) uniform sampler2D source;
void main() {
    vec2 halfSize = max(vec2(0.0), ubuf.videoRect.zw * 0.5);
    float radius = min(max(0.0, ubuf.cornerRadius), min(halfSize.x, halfSize.y));
    vec2 pixel = qt_TexCoord0 * ubuf.viewportSize;
    vec2 offset = abs(pixel - ubuf.videoRect.xy - halfSize) - halfSize + radius;
    float distance = length(max(offset, vec2(0.0))) + min(max(offset.x, offset.y), 0.0) - radius;
    // This is premultiplied scene color. Outside the exact native video
    // rectangle keep the Library; inside reveal the existing renderer.
    float outside = smoothstep(-0.6, 0.6, distance);
    fragColor = texture(source, qt_TexCoord0) * (ubuf.qt_Opacity * outside);
}
