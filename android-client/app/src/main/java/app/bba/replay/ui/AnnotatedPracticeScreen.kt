package app.bba.replay.ui

import androidx.annotation.OptIn
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import app.bba.replay.data.*
import app.bba.replay.player.clockText
import app.bba.replay.player.movieAudioAttributes
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

@Composable
internal fun AnnotatedPracticeScreen(repository: AnnotatedPracticeRepository, back: () -> Unit) {
    val session = remember(repository) { AnnotatedPracticeSession(repository) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(session) { session.load() }
    FlowPage("真实对照", false, back) {
        Text("标注比赛练习", style = MaterialTheme.typography.titleLarge)
        Text("比较同一选手在不同场次的第三拍处境。成绩反映预判与标注规则的一致程度。", color = Muted)
        session.error?.let { MessageCard(it) }
        if (session.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        val card = session.card
        if (card == null) {
            if (!session.busy) Button({ scope.launch { session.load() } }) { Text("刷新题库") }
            return@FlowPage
        }
        val answered = card.questions.count { it.result != null }
        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("已答 $answered / ${card.questions.size}", style = MaterialTheme.typography.titleMedium)
                Text("计分正确 ${card.correct} / ${card.counted} · 待核 ${card.skipped}")
                Text(card.accuracy?.let { "正确率 ${percentage(it)}" } ?: "尚无计分题", color = CourtGreen)
            }
        }
        if (card.questions.isEmpty()) {
            Text("当前题库没有可练习题目。", color = Muted)
            BbaOutlinedButton({ scope.launch { session.load() } }) { Text("刷新题库") }
            return@FlowPage
        }
        var menu by remember { mutableStateOf(false) }
        Box {
            BbaOutlinedButton({ menu = true }, enabled = !session.busy && !session.awaitingConfirmation) {
                Text("选择题目 / 复看已答题")
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, modifier = Modifier.heightIn(max = 340.dp)) {
                card.questions.forEachIndexed { index, question ->
                    DropdownMenuItem(text = { Text("第 ${index + 1} 题 · ${if (question.result == null) "未答" else "已答"}") },
                        onClick = { menu = false; session.selectQuestion(question.id) })
                }
                if (answered == card.questions.size) DropdownMenuItem(text = { Text("查看成绩") },
                    onClick = { menu = false; session.selectQuestion(null) })
            }
        }
        val question = session.question
        if (question == null) {
            Text(if (answered == card.questions.size) "全部题目已完成" else "请选择题目", style = MaterialTheme.typography.headlineSmall)
            Text("可从题目列表复看已揭晓的三拍证据。", color = Muted)
            return@FlowPage
        }
        val index = card.questions.indexOfFirst { it.id == question.id } + 1
        Text("第 $index 题 · ${card.players[question.playerId]} 对 ${card.players[question.opponentId]}",
            style = MaterialTheme.typography.titleMedium)
        Text("${sideLabel(question.side)}指定选手在哪段的第三拍更主动？")
        val result = question.result
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            PracticeSlot.entries.forEach { slot ->
                FilterChip(session.slot == slot, { session.selectSlot(slot) }, enabled = !session.busy,
                    label = { Text("$slot · ${if (result != null) "完整回放" else if (slot in session.watched) "已看完" else "前两拍"}") })
            }
        }
        val reveal = result?.clips?.singleOrNull { it.slot == session.slot }
        val preview = question.clips.singleOrNull { it.slot == session.slot }
        val clipKey = session.clipKey
        val url = session.clipUrl
        if (clipKey != null && url != null) {
            PracticeClipPlayer(clipKey, url, repository.mediaClient, reveal?.clipMs.orEmpty(),
                onEnded = session::watchedToEnd, onAnswerRequired = { key -> scope.launch { session.replayRequiresAnswer(key) } })
            if (result == null) {
                Text(preview?.firstTwoMs.orEmpty().mapIndexed { n, ms -> "第 ${n + 1} 拍 ${clockText(ms)}" }.joinToString(" · "), color = Muted)
                Text("播放至结尾后可记录该段已看完，允许重播。", color = Muted)
            } else if (reveal != null) {
                Text("来源场次 ${reveal.matchId.ifBlank { "缺失" }} · 回合 ${reveal.rallyId.ifBlank { "缺失" }}", color = Muted)
                repeat(3) { n ->
                    val stroke = reveal.strokes.getOrNull(n)?.takeIf(String::isNotBlank) ?: "缺失"
                    val level = reveal.levels.getOrNull(n)?.takeIf(String::isNotBlank) ?: "缺失"
                    val position = reveal.clipMs.getOrNull(n)?.let(::clockText) ?: "缺失"
                    val frame = reveal.sourceFrames.getOrNull(n)?.toString() ?: "缺失"
                    Text("第 ${n + 1} 拍 · $stroke · $level · 片内 $position · 来源帧 $frame")
                }
            }
        } else if (result != null) {
            BbaOutlinedButton({ scope.launch { session.load() } }, enabled = !session.busy) { Text("刷新题库及回放") }
        }
        if (result == null) {
            Text("首次提交后不能改答案，待核也会揭晓且不计分。", color = Muted)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                AnnotatedChoice.entries.forEach { value ->
                    FilterChip(session.choice == value, { session.choose(value) },
                        enabled = session.watched.size == 2 && !session.busy && !session.awaitingConfirmation,
                        label = { Text(choiceLabel(value)) })
                }
            }
            if (session.watched.size < 2) Text("请先看完 A、B 两段前两拍。", color = Muted)
            Button({ scope.launch { session.submit() } }, Modifier.fillMaxWidth(), enabled = session.canSubmit) {
                Text(if (session.awaitingConfirmation) "核对并重试原答案" else "确认提交")
            }
        } else {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(when (result.correct) { true -> "预判正确"; false -> "预判与参考不同"; null -> "待核 · 不计分" },
                        style = MaterialTheme.typography.titleLarge)
                    Text("本人选择 ${choiceLabel(result.choice)} · 参考答案 ${result.answer}")
                }
            }
            Button(session::next, Modifier.fillMaxWidth(), enabled = !session.busy) {
                Text(if (answered == card.questions.size) "查看成绩" else "下一题")
            }
        }
    }
}

private fun choiceLabel(choice: AnnotatedChoice) = if (choice == AnnotatedChoice.UNSURE) "待核" else choice.name

@OptIn(UnstableApi::class)
@Composable
internal fun PracticeClipPlayer(
    key: PracticeClipKey, url: String, client: OkHttpClient, shotTimes: List<Long?>,
    onEnded: (PracticeClipKey) -> Unit, onAnswerRequired: (PracticeClipKey) -> Unit,
    onMediaProblem: (PracticeClipKey, String?, Int?) -> Unit = { _, _, _ -> },
) {
    val context = LocalContext.current.applicationContext
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var retry by remember(key) { mutableIntStateOf(0) }
    val playbackAttempt = retry
    val player = remember(key, url, client, retry) {
        ExoPlayer.Builder(context).setMediaSourceFactory(DefaultMediaSourceFactory(OkHttpDataSource.Factory(client)))
            .setAudioAttributes(movieAudioAttributes(), true).build()
    }
    var intent by remember(player) { mutableStateOf(false) }
    var ready by remember(player) { mutableStateOf(false) }
    var failure by remember(player) { mutableStateOf(false) }
    var failureCode by remember(player) { mutableStateOf<String?>(null) }
    val ended by rememberUpdatedState(onEnded)
    val needsAnswer by rememberUpdatedState(onAnswerRequired)
    val mediaProblem by rememberUpdatedState(onMediaProblem)
    DisposableEffect(player) {
        var active = true
        var actuallyPlayed = false
        val listener = object : Player.Listener {
            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (isPlaying) actuallyPlayed = true
            }
            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) { intent = playWhenReady }
            override fun onPlaybackStateChanged(playbackState: Int) {
                ready = playbackState == Player.STATE_READY || playbackState == Player.STATE_ENDED
                if (playbackState == Player.STATE_ENDED) {
                    intent = false
                    if (active && retry == playbackAttempt && actuallyPlayed && !key.reveal && player.duration > 0) ended(key)
                }
            }
            override fun onPlayerError(error: PlaybackException) {
                if (!active || retry != playbackAttempt) return
                failure = true
                val http = generateSequence<Throwable>(error) { it.cause }
                    .filterIsInstance<HttpDataSource.InvalidResponseCodeException>().firstOrNull()
                val code = http?.let { response -> runCatching { moshi.adapter(FailureEnvelope::class.java)
                    .fromJson(response.responseBody.decodeToString())?.error?.code }.getOrNull() }
                failureCode = code
                if (key.reveal && http?.responseCode == 403 && code == "ANSWER_REQUIRED") needsAnswer(key)
                else mediaProblem(key, code, http?.responseCode)
            }
        }
        player.addListener(listener)
        player.setMediaItem(MediaItem.fromUri(url))
        player.prepare()
        onDispose {
            active = false
            player.removeListener(listener)
            player.release()
        }
    }
    DisposableEffect(player, lifecycle) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) player.pause() }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    AndroidView(factory = { PlayerView(it).also { view ->
        view.useController = false
        view.setEnableComposeSurfaceSyncWorkaround(true)
        view.player = player
    } }, modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9),
        onReset = null, onRelease = { it.player = null }, update = { it.player = player })
    if (failure) MessageCard(if (failureCode == "CLIP_UNAVAILABLE") "服务端片段生成暂未成功，请重试。"
        else "片段暂时无法播放，请检查网络后重试。", "重试") { retry++ }
    else {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({
                if (player.playWhenReady && player.playbackState != Player.STATE_ENDED) player.pause()
                else {
                    if (player.playbackState == Player.STATE_ENDED) player.seekTo(0)
                    player.play()
                }
            }, enabled = ready || intent) { Text(if (intent) "暂停" else "播放") }
            BbaOutlinedButton({ player.seekTo(0); player.play() }, enabled = ready) { Text("从头重播") }
        }
        if (!ready) Text("正在加载片段", color = Muted)
        if (key.reveal) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            shotTimes.take(3).forEachIndexed { index, ms ->
                TextButton({ if (ms != null) { player.pause(); player.seekTo(ms) } },
                    enabled = ready && ms != null && ms >= 0 && ms < player.duration) {
                    Text("第 ${index + 1} 拍")
                }
            }
        }
    }
}

@Composable
internal fun MatchBaselineScreen(repository: AnnotatedPracticeRepository, back: () -> Unit) {
    var data by remember(repository) { mutableStateOf<MatchBaselines?>(null) }
    var error by remember(repository) { mutableStateOf<String?>(null) }
    var attempt by remember(repository) { mutableIntStateOf(0) }
    var loading by remember(repository) { mutableStateOf(true) }
    var selected by remember(repository) { mutableStateOf<String?>(null) }
    LaunchedEffect(repository, attempt) {
        loading = true
        error = null
        try {
            val received = repository.baselines()
            data = received
            selected = selected?.takeIf { it in received.players } ?: received.players.keys.firstOrNull()
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) { error = practiceFailure(problem) }
        finally { loading = false }
    }
    FlowPage("比赛基线", false, back) {
        Text("标注比赛练习 · 跨场基线", style = MaterialTheme.typography.titleLarge)
        Text("仅覆盖已标注片段，展示各场有效样本与达成次数。与本机训练自记独立。", color = Muted)
        if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
        error?.let { MessageCard(it, "重试") { attempt++ } }
        val baseline = data ?: return@FlowPage
        var expanded by remember { mutableStateOf(false) }
        Box {
            BbaOutlinedButton({ expanded = true }) { Text(baseline.players[selected] ?: "选择运动员") }
            DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
                baseline.players.forEach { (id, name) ->
                    DropdownMenuItem(text = { Text(name) }, onClick = { selected = id; expanded = false })
                }
            }
        }
        val records = selected?.let(baseline::forPlayer).orEmpty()
        if (records.isEmpty()) Text("当前选手暂无比赛基线。", color = Muted)
        records.forEach { (matchId, rows) ->
            val source = baseline.source(matchId)
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(source?.event ?: rows.first().scene, style = MaterialTheme.typography.titleMedium)
                    Text(source?.day ?: rows.first().day, color = Muted)
                    TrainingGoal.entries.forEach { goal ->
                        val row = rows.singleOrNull { it.k == goal.key }
                        Text(goal.title, style = MaterialTheme.typography.labelLarge)
                        Text(row?.ratio?.let { "${row.success} / ${row.total} · ${percentage(it)}" }
                            ?: "暂无有效样本")
                        row?.ratio?.let { LinearProgressIndicator({ it.toFloat() }, Modifier.fillMaxWidth()) }
                    }
                }
            }
        }
    }
}
