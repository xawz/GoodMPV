.pragma library

// Pure client geometry; the persisted width and normalized position are
// independent of the current monitor/window/DPI and are clamped only for use.
var aspect = 16 / 9
function finite(v, fallback) { v = Number(v); return isFinite(v) ? v : fallback }
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)) }
function bounds(w, h) {
    w = Math.max(1, finite(w, 1)); h = Math.max(1, finite(h, 1))
    var pad = Math.min(14, w / 8, h / 8)
    var top = Math.min(48, h / 5)
    return Qt.rect(pad, top, Math.max(1, w - 2 * pad), Math.max(1, h - top - pad))
}
function maxWidth(b) { return Math.max(1, Math.min(840, b.width, b.height * aspect)) }
function minWidth(b) { return Math.min(240, maxWidth(b)) }
function placed(w, fx, fy, b) {
    w = clamp(finite(w, 360), minWidth(b), maxWidth(b))
    var h = w / aspect
    return Qt.rect(b.x + (b.width - w) * clamp(finite(fx, 1), 0, 1),
                   b.y + (b.height - h) * clamp(finite(fy, 1), 0, 1), w, h)
}
function fitted(r, b) {
    var w = clamp(finite(r.width, 360), minWidth(b), maxWidth(b)), h = w / aspect
    return Qt.rect(clamp(finite(r.x, b.x), b.x, b.x+b.width-w),
                   clamp(finite(r.y, b.y), b.y, b.y+b.height-h), w, h)
}
function fractions(r, b) {
    r = fitted(r, b)
    var dx = b.width-r.width, dy = b.height-r.height
    return {width:r.width, x:dx > .01 ? clamp((r.x-b.x)/dx,0,1) : 0.5,
            y:dy > .01 ? clamp((r.y-b.y)/dy,0,1) : 0.5}
}
function moved(r, dx, dy, b) { return fitted(Qt.rect(r.x+dx,r.y+dy,r.width,r.height),b) }
function resized(r, edge, dx, dy, b) {
    r = fitted(r, b)
    var east=edge.indexOf("E")>=0, west=edge.indexOf("W")>=0
    var south=edge.indexOf("S")>=0, north=edge.indexOf("N")>=0
    if (!(east||west||south||north)) return r
    var xAnchor = east ? r.x : west ? r.x+r.width : r.x+r.width/2
    var yAnchor = south ? r.y : north ? r.y+r.height : r.y+r.height/2
    var signX = east ? 1 : west ? -1 : 0, signY = south ? 1 : north ? -1 : 0
    var delta
    if (signX && signY) {
        // Orthogonal projection along the 16:9 diagonal; a corner never
        // stretches the video or jumps when the dominant pointer axis flips.
        var q=1/aspect
        delta=(signX*dx+q*signY*dy)/(1+q*q)
    } else delta=signX ? signX*dx : signY*dy*aspect
    var lim=maxWidth(b), right=b.x+b.width, bottom=b.y+b.height
    lim=Math.min(lim,east?right-xAnchor:west?xAnchor-b.x:2*Math.min(xAnchor-b.x,right-xAnchor))
    lim=Math.min(lim,south?(bottom-yAnchor)*aspect:north?(yAnchor-b.y)*aspect:
                 2*Math.min(yAnchor-b.y,bottom-yAnchor)*aspect)
    // At a bound a centered edge may have less room than the normal minimum.
    // Keep the opposite anchor and clamp; the existing fitted rectangle is
    // always a safe positive starting point.
    lim=Math.max(1,lim)
    var w=clamp(r.width+finite(delta,0),Math.min(minWidth(b),lim),lim), h=w/aspect
    return fitted(Qt.rect(east?xAnchor:west?xAnchor-w:xAnchor-w/2,
                          south?yAnchor:north?yAnchor-h:yAnchor-h/2,w,h),b)
}
function stageClamp(r, w, h) {
    w=Math.max(1,finite(w,1));h=Math.max(1,finite(h,1))
    var x=clamp(finite(r.x,0),0,w-1), y=clamp(finite(r.y,0),0,h-1)
    return Qt.rect(x,y,clamp(finite(r.width,w),1,w-x),clamp(finite(r.height,h),1,h-y))
}
function tween(a,b,t,w,h) {
    function mix(x,y){return x+(y-x)*t}
    return stageClamp(Qt.rect(mix(a.x,b.x),mix(a.y,b.y),mix(a.width,b.width),mix(a.height,b.height)),w,h)
}
