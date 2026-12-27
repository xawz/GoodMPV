.pragma library

// Projection only: reads the already-published local/account models. No fetches,
// fuzzy identity matching, or provider status changes when switching layouts.
function list(v) { return v && v.length !== undefined ? v : [] }
function text(v) { return v === undefined || v === null ? "" : String(v) }
function num(v) { var n = Number(v); return isFinite(n) ? n : 0 }
function kindOf(c) {
    var k = text(c.category || c.kind).toLowerCase()
    return k === "anime" ? "Anime" : k === "movie" || k === "movies" ? "Movies" : "TV Shows"
}
function providerKey(kind, id) {
    var n = Number(id), k = text(kind)
    if (!isFinite(n) || n === 0 || Math.floor(n) !== n || ["tv", "anime", "movies"].indexOf(k) < 0) return ""
    return "provider:" + k + ":" + n
}
function localProvider(c) { var p=c.providerIdentity||{};return Number(p.id)>0?providerKey(p.kind,p.id):"" }
function localKey(c) { return c.id ? "local:" + String(c.id) : "" }
function unique(rows) { var seen = {}, out = []; for (var i = 0; i < rows.length; ++i) { var c = rows[i]; if (c && c.key && !seen[c.key]) { seen[c.key] = true; out.push(c) } } return out }
function score(v) { var n = Number(v); return isFinite(n) && n > 0 && n <= 10 ? n.toFixed(1) : "" }
function normalized(c, bucket, localByKey, localById) {
    if (!c || !c.title) return null
    var remote = !!providerKey(c.kind, c.sid), local = null
    if (c.localId && localById[String(c.localId)]) local = localById[String(c.localId)]
    if (!local && remote) local = localByKey[providerKey(c.kind, c.sid)] || null
    if (!remote && c.id) local = localById[String(c.id)] || c
    var lid = text(local && local.id || c.localId || (!remote ? c.id : ""))
    var key = local ? localKey(local) : remote ? providerKey(c.kind, c.sid) : lid ? "local:" + lid : ""
    if (!key) return null
    var kind = remote ? kindOf(c) : kindOf(local || c), dropped = bucket === "dropped" || c.status === "dropped" || c.dropped === true
    var tag = text(c.tag || c.badge)
    if (dropped) tag = "DROPPED"
    else if (bucket === "continue") tag = "CONTINUE"
    else if (bucket === "hold") tag = "ON HOLD"
    else if (bucket === "completed" || (!remote && c.watched === true)) tag = "COMPLETED"
    else if (bucket === "coming" && !tag) tag = "COMING SOON"
    else if (bucket === "plan" && !tag) tag = "PLAN TO WATCH"
    else if (bucket === "recent" && !tag) tag = "RECENTLY WATCHED"
    else if (bucket === "added" && !tag) tag = "RECENTLY ADDED"
    var art = text(local && local.art || c.art || c.poster), wide = text(c.still || c.wide || (local && local.still) || art)
    var progress = Math.max(0, Math.min(100, num(c.progress) * (num(c.progress) <= 1 ? 100 : 1)))
    var ar = bucket === "upNext" && c.arWatched !== true && (c.arPath || (c.arQuery && c.arQuery.kind === "episode" && c.arQuery.episode > 0)) ? c : null
    return {key:key,id:lid || key,localId:lid,title:text(c.title),kind:kind,year:num(c.year || (local && local.year)),rating:score(c.rating || c.simklRating || c.mean),
        next:text(c.code || c.next || c.cap || c.sub || (kind === "Movies" ? "Movie" : "")),remaining:dropped ? 0 : Math.max(0,num(c.cnt || c.remaining)),progress:dropped ? 0 : progress,
        timeLeft:text(c.timeLeft || (bucket === "continue" ? c.sub : dropped ? "Dropped" : "")),tag:tag,release:bucket === "coming" ? text(c.cap || c.when) : text(c.release),
        description:text(c.description || c.overview),art:art,wide:wide,bg:text((local && local.bg) || c.bg || "#20212a"),fg:text((local && local.fg) || c.fg || "#e4e4e8"),
        canPlay:!!(lid || (!remote && c.path) || (ar && c.arPath)),path:!remote ? text(c.path) : ar ? text(c.arPath) : "",arCard:ar,arStatus:ar ? "unknown" : "",raw:c,source:remote ? "remote" : "local",last:num(c.lastAt || c.last),added:num(c.added),watched:c.watched === true,localOnly:c.localOnly === true}
}
function project(localCards, resumeCards, account, filter) {
    account = account || {}; var localByKey = {}, localById = {}, i, c
    localCards = list(localCards)
    for (i = 0; i < localCards.length; ++i) { c = localCards[i]; if (!c || !c.id) continue; localById[String(c.id)] = c; var k = localProvider(c); if (k) localByKey[k] = Object.prototype.hasOwnProperty.call(localByKey,k) ? false : c }
    function rows(values, bucket) { var out = []; values = list(values); for (var j = 0; j < values.length; ++j) { var n = normalized(values[j], bucket, localByKey, localById); if (n) out.push(n) } return unique(out) }
    var plan = account.plan || {}, local = rows(localCards,"local")
    var drop = rows(account.dropped,"dropped").filter(function(x){ return x.kind !== "Movies" }), droppedKeys={}, droppedProviders={}
    for(i=0;i<drop.length;++i){droppedKeys[drop[i].key]=true;var pk=providerKey(drop[i].raw.kind,drop[i].raw.sid);if(pk)droppedProviders[pk]=true}
    function isDropped(x){return !!droppedKeys[x.key]||x.tag==="DROPPED"||!!droppedProviders[localProvider(x.raw)]||!!droppedProviders[providerKey(x.raw.kind,x.raw.sid)]}
    function active(values) { return values.filter(function(x){return !isDropped(x)}) }
    local=local.map(function(x){if(!isDropped(x))return x;var v=Object.assign({},x);v.tag="DROPPED";v.remaining=0;v.progress=0;return v})
    var completed = active(unique(rows(account.completed,"completed").concat(local.filter(function(x){return x.watched}).map(function(x){var v=Object.assign({},x);v.tag="COMPLETED";return v}))))
    var localRecent=local.filter(function(x){return x.last>0}).sort(function(a,b){return b.last-a.last}).map(function(x){var v=Object.assign({},x);if(!v.tag)v.tag="RECENTLY WATCHED";return v})
    var localAdded=local.filter(function(x){return x.added>0}).sort(function(a,b){return b.added-a.added}).map(function(x){var v=Object.assign({},x);if(!v.tag)v.tag="RECENTLY ADDED";return v})
    var s = {continue:active(rows(resumeCards,"continue")),upNext:active(rows(account.mylist,"upNext")),coming:active(rows(account.airing,"coming")),
        plan:active(rows(list(plan.TV).concat(list(plan.Anime),list(plan.Movies)),"plan")),hold:active(rows(account.hold,"hold").filter(function(x){return x.kind!=="Movies"})),dropped:drop,
        recent:unique(rows(account.recent,"recent").concat(localRecent)),added:unique(rows(account.added,"added").concat(localAdded)).sort(function(a,b){return b.added-a.added}),completed:completed,local:local}
    s.all = unique(s.continue.concat(s.upNext,s.coming,s.plan,s.hold,s.dropped,s.recent,s.added,s.completed,s.local))
    if(filter && filter!=="All") { Object.keys(s).forEach(function(k){s[k]=s[k].filter(function(x){return x.kind===filter})}) }
    return s
}