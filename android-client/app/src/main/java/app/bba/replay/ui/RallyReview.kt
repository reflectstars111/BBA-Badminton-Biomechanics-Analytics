package app.bba.replay.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.*
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun RallyReview(report: ReplayReport, rallies: List<Rally>, session: ReplayControls,
    mediaClient: OkHttpClient, initialPanel: Int = 0, initialItem: Int = 0,
    initialContext: RallyReviewContext? = null, onContext: ((RallyReviewContext) -> RallyReviewContext) -> Unit = {},
    reviewPreview: Boolean = false, reviewAction: ((ReviewOp, String?, Long?) -> Unit)? = null,
    openPractice: (() -> Unit)? = null, browseRallyId: String? = null, onBrowseHandled: () -> Unit = {},
    identity: ReportIdentity? = null, openPersonalPractice: (() -> Unit)? = null) {
    // The report owns the review selection. Previews without a report owner use local state.
    var previewContext by remember(report.id, report.revision, report.scope) {
        mutableStateOf(RallyReviewContext(panel = initialPanel).forReport(report))
    }
    val context = initialContext ?: previewContext
    val panel = context.panel
    val selectedRally = context.rallyId
    val sideFilter = context.side
    fun changeContext(update: (RallyReviewContext) -> RallyReviewContext) {
        if (initialContext != null) onContext(update) else previewContext = update(previewContext)
    }
    var openWindow by rememberSaveable { mutableStateOf<String?>(null) }
    var chart by remember(report.id, report.revision) { mutableStateOf<ReportChart?>(null) }
    val rallyCharts = remember(report) { report.chartGroups().byRally }
    // A restored selected card is a browse target, independent of the paused video position.
    var browsing by rememberSaveable { mutableStateOf(initialContext?.rallyId != null) }

    val initialRallyIndex = initialContext?.rallyId?.let { id -> rallies.indexOfFirst { it.id == id }.takeIf { it >= 0 }?.plus(1) }
    val rallyList = rememberLazyListState(initialFirstVisibleItemIndex = initialRallyIndex ?: initialItem.takeIf { initialPanel == 0 } ?: 0)
    val turnList = rememberLazyListState(initialFirstVisibleItemIndex = initialItem.takeIf { initialPanel == 1 } ?: 0)
    val opposition = remember(report) { report.canReviewOpposition() }
    val showPressure = remember(report) { report.hasOppositionData() }
    val selectedSide = sideFilter.takeIf { it in report.availableSides() }
    LaunchedEffect(browseRallyId) {
        val index = rallies.indexOfFirst { it.id == browseRallyId }
        if (index >= 0) {
            browsing = true
            changeContext { it.copy(panel = 0, rallyId = browseRallyId) }
            rallyList.scrollToItem(index + 1)
            onBrowseHandled()
        }
    }
    Column(Modifier.fillMaxSize()) {
        if (openPersonalPractice != null) {
            BbaOutlinedButton(openPersonalPractice, Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp)) {
                Text("用本场练习")
            }
        }
        if (opposition || openPractice != null) SecondaryTabRow(selectedTabIndex = if (opposition) panel else 0) {
            (if (opposition) listOf("逐回合", "攻防转折") else listOf("逐回合")).forEachIndexed { index, text ->
                Tab(panel == index, { changeContext { it.copy(panel = index) } }, text = { Text(text) },
                    selectedContentColor = MaterialTheme.colorScheme.primary,
                    unselectedContentColor = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (openPractice != null) Tab(false, openPractice, text = { Text("预判练习") })
        }
        if (opposition && panel == 1) {
            InitiativePanel(report, session, context, ::changeContext, openWindow, { openWindow = it }, turnList)
        } else {
            val timelines = remember(report) { rallies.associate { it.id to report.timeline(it) } }
            val playing by remember(rallies, session) {
                derivedStateOf {
                    if (session.track == VideoTrack.SOURCE) playingRally(rallies, session.position) else null
                }
            }
            val highlighted by remember(timelines, session) {
                derivedStateOf { playing?.let { currentEvent(timelines[it.id].orEmpty(), it.id, session.position) } }
            }
            val selectedCannotSeek = rallies.firstOrNull { it.id == selectedRally }?.let { !session.canSeekSource(it.startMs) } == true
            val opened = if (browsing || session.failed || session.controlsLocked || selectedCannotSeek) selectedRally ?: playing?.id
                else playing?.id ?: selectedRally
            val list = rallyList
            val scope = rememberCoroutineScope()
            LaunchedEffect(playing?.id) {
                val current = playing ?: return@LaunchedEffect
                if (session.isPlaying && !browsing && browseRallyId == null) {
                    val index = rallies.indexOf(current) + 1
                    if (list.layoutInfo.visibleItemsInfo.none { it.index == index }) list.scrollToItem(index)
                }
            }

            LazyColumn(state = list, contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                item("rally-header") {
                    if (reviewPreview) Text("复核预览 · 不保存", color = CourtGreen, style = MaterialTheme.typography.labelLarge)
                    if (reviewAction != null) TextButton({ reviewAction(ReviewOp.UNDO, null, null) }) { Text("撤销上次复核") }
                    Text(when {
                        session.track != VideoTrack.SOURCE -> "当前播放分析成片 · 点选回合可定位原片"
                        playing == null -> "回合间隔"
                        else -> "原片位置在第 ${rallies.indexOf(playing) + 1} 回合"
                    }, color = Muted)
                    Text("点击单拍定位并暂停。", color = Muted, style = MaterialTheme.typography.bodySmall)
                    SideFilters(report.availableSides(), selectedSide, { selected -> changeContext { it.copy(side = selected) } }, "全部拍次")
                    identity?.takeIf { it.matches(report) }?.let { mapped ->
                        mapped.observedChanges(report).forEach { change ->
                            Text("已观察换边 · 原片帧 ${change.beforeEndFrame} 至 ${change.afterStartFrame} · 近端 ${mapped.players[change.nearBefore]} → ${mapped.players[change.nearAfter]}",
                                color = Muted, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    if (rallies.isEmpty()) Text("暂无可复盘回合。", color = Muted)
                }
                itemsIndexed(rallies, key = { _, rally -> rally.id }) { index, rally ->
                    val isCurrent = playing?.id == rally.id
                    OutlinedCard(Modifier.fillMaxWidth(),
                        border = BorderStroke(1.dp, if (isCurrent) CourtGreen else MaterialTheme.colorScheme.outlineVariant),
                        colors = CardDefaults.outlinedCardColors(containerColor = if (isCurrent)
                            MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerLow,
                            contentColor = MaterialTheme.colorScheme.onSurface)) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(rallyDisplayLabel(index, rally.id), style = MaterialTheme.typography.titleMedium,
                                        fontWeight = FontWeight.SemiBold)
                                    identity?.names(report, rally.id)?.let { (near, far) ->
                                        Text("近端 $near · 远端 $far", color = Muted, style = MaterialTheme.typography.bodySmall)
                                    }
                                    if (isCurrent) Text("当前播放回合", color = CourtGreen, style = MaterialTheme.typography.labelMedium)
                                }
                                TextButton({
                                    browsing = false
                                    if (session.canSeekSource(rally.startMs)) session.seekReportedShot(rally.startMs) {
                                        LocationContext(LocationOperation.RALLY_START, rally.id, sourceFps = rally.fps)
                                    }
                                    changeContext { it.copy(rallyId = rally.id) }
                                    scope.launch { list.animateScrollToItem(index + 1) }
                                }, enabled = rally.endMs() != null,
                                    contentPadding = PaddingValues(horizontal = 4.dp)) {
                                    Text(if (session.canSeekSource(rally.startMs)) "定位回合" else "展开回合")
                                }
                            }
                            Text("${clockText(rally.startMs.coerceAtLeast(0))} – ${rally.endMs()?.let(::clockText) ?: "缺失"}",
                                style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace)
                            val samples = when {
                                rally.events != null -> "${timelines[rally.id].orEmpty().size} 拍"
                                timelines[rally.id].isNullOrEmpty() -> "拍次缺失"
                                else -> "已知 ${timelines[rally.id]?.size} 拍 · 片段"
                            }
                            Text("${rally.durationMs.takeIf { it > 0 }?.let(::clockText) ?: "时长缺失"} · $samples",
                                color = Muted, style = MaterialTheme.typography.bodySmall)
                            RallyObservations(rally.quality)
                            if (rallyCharts[rally.id].orEmpty().isNotEmpty()) Text("本回合图表 · ${rallyCharts[rally.id].orEmpty().size} 张",
                                style = MaterialTheme.typography.labelLarge)
                            rallyCharts[rally.id].orEmpty().forEach { item ->
                                ReportChartEntry(item) { session.pause(); chart = item }
                            }
                            if (opened == rally.id) {
                                val events = timelines[rally.id].orEmpty()
                                val displayed = events.withIndex().filter { selectedSide == null || it.value.shot.side == selectedSide }
                                if (reviewAction != null) {
                                    if (report.canAddShot(rally.id)) TextButton({
                                        changeContext { it.copy(rallyId = rally.id) }; session.pause()
                                        reviewAction(ReviewOp.ADD, rally.id, null)
                                    }) { Text("补拍") }
                                    else Text("本回合缺少可靠的原始事件或帧信息，部分复核操作不可用。", color = Muted,
                                        style = MaterialTheme.typography.bodySmall)
                                }
                                if (displayed.isEmpty()) Text("当前筛选暂无可回看的拍次。", color = Muted)
                                displayed.forEach { (number, timed) ->
                                    val frame = timed.shot.frame
                                    val editable = frame != null && report.reviewShot(rally.id, frame) == timed.shot
                                    ShotRow("第 ${number + 1} 拍", timed.shot, timed.ms, timed == highlighted,
                                        session.canSeekSource(timed.ms), showPressure = showPressure,
                                        review = if (reviewAction != null && editable) {
                                            { changeContext { it.copy(rallyId = rally.id) }
                                                if (session.canSeekSource(timed.ms)) session.seekReportedShot(timed.ms) {
                                                    rally.locationContext(timed.shot, LocationOperation.RALLY_SHOT)
                                                }
                                                session.pause()
                                                reviewAction(ReviewOp.CONFIRM, rally.id, frame) }
                                        } else null,
                                        onSeek = {
                                            session.seekReportedShot(timed.ms) { rally.locationContext(timed.shot, LocationOperation.RALLY_SHOT) }
                                            changeContext { it.copy(rallyId = rally.id) }
                                        })
                                }
                                RallyMotion(rally, report.availableSides(), selectedSide)
                            }
                        }
                    }
                }
            }
        }
    }
    chart?.takeIf { it in report.visibleCharts() }?.let { ReportChartDialog(it, mediaClient) { chart = null } }
}

@Composable
private fun RallyObservations(quality: RallyQuality?) {
    if (quality == null) {
        Text("观测完整性 · 未提供", color = Muted, style = MaterialTheme.typography.labelSmall)
        return
    }
    var expanded by rememberSaveable { mutableStateOf(false) }
    val grade = when (quality.grade) {
        "good" -> "良好"
        "review" -> "建议复核"
        "poor" -> "较低"
        "unavailable" -> "不可评估"
        else -> "未提供"
    }
    val score = quality.score?.takeIf { it in 0..100 }?.let { "$it/100" }
        ?: if (quality.grade == "unavailable") "不可评估" else "未提供"
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("观测完整性 · $score · $grade", Modifier.weight(1f),
            style = MaterialTheme.typography.titleSmall)
        TextButton({ expanded = !expanded }, contentPadding = PaddingValues(horizontal = 4.dp)) {
            Text(if (expanded) "收起" else "详情")
        }
    }
    val reasons = quality.reasons.orEmpty().filter { it.isNotBlank() }
    if (reasons.isEmpty()) Text("原因未提供", color = Muted, style = MaterialTheme.typography.bodySmall)
    else reasons.forEach { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
    Text("分数反映球员与球的观测覆盖，球技与球种识别准确率需另行评估。",
        color = Muted, style = MaterialTheme.typography.labelSmall)
    if (expanded) {
        listOf("near" to "近端", "far" to "远端", "shuttle" to "羽毛球").forEach { (key, label) ->
            val value = quality.coverage?.get(key)?.takeIf { it.isFinite() && it in 0.0..1.0 }
            Text("$label 有效观测覆盖率 · ${value?.let(::percentage) ?: "未提供"}", color = Muted)
        }
        val confidence = when (quality.confidence) {
            "high" -> "高"
            "medium" -> "中"
            "low" -> "低"
            "unknown" -> "未知"
            else -> "未提供"
        }
        Text("观测置信等级 · $confidence", color = Muted)
        Text("标定 · ${when (quality.calibrationOk) { true -> "通过"; false -> "未通过"; null -> "未提供" }}", color = Muted)
    }
}

@Composable
private fun RallyMotion(rally: Rally, sides: List<String>, selected: String?) {
    fun visible(side: String?): Boolean =
        if (selected != null) side == selected else sides.size == 2 || side in sides
    val phases = rally.phases.orEmpty().filter { visible(it.side) }
    val speeds = rally.estimatedSpeeds.orEmpty().filter { visible(it.side) }
    var showPhases by rememberSaveable(rally.id, selected) { mutableStateOf(false) }
    var showSpeeds by rememberSaveable(rally.id, selected) { mutableStateOf(false) }
    if (phases.isNotEmpty()) {
        TextButton({ showPhases = !showPhases }, Modifier.fillMaxWidth()) {
            Text("动作阶段 · ${phases.size} 条 · ${if (showPhases) "收起" else "查看明细"}")
        }
        if (showPhases) phases.forEach { phase ->
            val frame = if (phase.startFrame != null && phase.endFrame != null)
                " · 帧范围 ${phase.startFrame}–${phase.endFrame}" else " · 帧范围缺失"
            Text("${sideLabel(phase.side)} · ${phase.phase?.let(::phaseLabel) ?: "阶段待核"}$frame", color = Muted)
        }
    }
    if (speeds.isNotEmpty()) {
        TextButton({ showSpeeds = !showSpeeds }, Modifier.fillMaxWidth()) {
            Text("离拍速度 · 实验估计 · ${speeds.size} 条 · ${if (showSpeeds) "收起" else "查看明细"}")
        }
        if (showSpeeds) speeds.forEach { speed ->
            val frame = speed.frame?.let { " · 第 ${it} 帧" } ?: " · 帧号缺失"
            val measured = if (speed.eligibility == "not_eligible") "不可分析" else metricText(speed.kmh, "km/h")
            Text("${sideLabel(speed.side)} · $measured$frame", color = Muted)
        }
    }
}

private fun phaseLabel(phase: String) = when (phase) {
    "preparation", "ready" -> "准备"
    "acceleration" -> "加速"
    "contact", "contact_window" -> "触球"
    "follow_through" -> "随挥"
    "recovery" -> "恢复"
    else -> phase
}

@Composable
internal fun SideFilters(sides: List<String>, selected: String?, onSelect: (String?) -> Unit, all: String) {
    if (sides.isEmpty()) return
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (sides.size > 1) {
            FilterChip(selected == null, { onSelect(null) }, label = { Text(all) })
        }
        sides.forEach { side ->
            FilterChip(selected == side || sides.size == 1, { onSelect(side) }, label = { Text(sideLabel(side)) })
        }
    }
}

@Composable
private fun InitiativePanel(
    report: ReplayReport, session: ReplayControls, context: RallyReviewContext,
    changeContext: ((RallyReviewContext) -> RallyReviewContext) -> Unit,
    openWindow: String?, pickWindow: (String?) -> Unit,
    list: LazyListState,
) {
    val side = context.turnSide
    val opener = context.opener
    val outcome = context.outcome
    val turns = remember(report) { report.turnEvidence() }
    val sideTurns = turns.filter { side == null || it.side == side }
    val strokes = turns.openerChoices(side)
    val byOpener = sideTurns.filter { opener == null || it.openerLabel() == opener }
    val visible = byOpener.filter { outcome == null || it.outcome == outcome }
    fun pickOpener(value: String?) = changeContext { it.withTurnFilters(turns, opener = value) }
    fun pickOutcome(value: TurnOutcome?) = changeContext { it.withTurnFilters(turns, outcome = value) }
    val summary = if (side == null) report.initiative else report.initiativeBySide[side]
    LazyColumn(state = list, contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item("initiative-summary") {
            SectionTitle("第三拍主动权")
            if (report.scope == "dual_side") SideFilters(report.availableSides(), side, { selected ->
                changeContext { it.withTurnFilters(turns, side = selected) }
            }, "全场")
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("统计范围 · ${if (side == null) "全场" else sideLabel(side)}", fontWeight = FontWeight.SemiBold)
                    InitiativeSummary(summary, if (side == null) "全场" else sideLabel(side))
                }
            }
        }
        if (report.scope == "dual_side") {
            item("initiative-filters") {
                SectionTitle("可回放片段")
                Text("片段筛选结果 · ${visible.size} 组可回看证据", style = MaterialTheme.typography.bodySmall, color = Muted)
                Text("筛选仅应用于以下证据片段。", style = MaterialTheme.typography.bodySmall, color = Muted)
                ChoiceMenu("起手球种", opener ?: "全部", listOf(null to "全部") + strokes.map { it to it }, ::pickOpener)
                ChoiceMenu("第三拍处境", outcome?.label ?: "全部",
                    listOf(null to "全部") + TurnOutcome.entries.map { it to it.label }, ::pickOutcome)
                if (side != null || opener != null || outcome != null) TextButton({
                    changeContext { it.withTurnFilters(turns, side = null, opener = null, outcome = null) }
                    pickWindow(null)
                }) { Text("清空筛选") }
                if (visible.isEmpty()) Text("当前筛选没有可核对的连续三拍。", color = Muted)
                if (outcome != null) {
                    val opposite = when (outcome) {
                        TurnOutcome.KEPT -> TurnOutcome.LOST
                        TurnOutcome.LOST, TurnOutcome.EVEN -> TurnOutcome.KEPT
                    }
                    if (byOpener.any { it.outcome == opposite }) {
                        TextButton({ pickOutcome(opposite) }) { Text("对照第三拍${opposite.label}的片段") }
                    }
                }
            }
            itemsIndexed(visible, key = { _, turn -> turn.replay.id }) { index, turn ->
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("${sideLabel(turn.side)} · ${turn.openerLabel()} · 第三拍${turn.outcome.label}",
                            style = MaterialTheme.typography.titleMedium, color = when (turn.outcome) {
                                TurnOutcome.KEPT -> CourtGreen
                                TurnOutcome.EVEN -> Muted
                                TurnOutcome.LOST -> ColorPressure
                            })
                        EvidenceCard(turn.replay, index, session, openWindow == turn.replay.id, {
                            pickWindow(if (openWindow == turn.replay.id) null else turn.replay.id)
                        }, tactical = true)
                    }
                }
            }
        }
    }
}

@Composable
private fun InitiativeSummary(value: Initiative?, label: String) {
    if (value == null) {
        MessageCard("${label}暂未提供主动权统计。")
        return
    }
    Text("满足条件的连续三拍 · ${eligibilityLabel(value.eligibility)}", color = Muted, style = MaterialTheme.typography.bodySmall)
    Text(value.reason ?: "主动起手、对手受压的窗口", color = Muted, style = MaterialTheme.typography.bodySmall)
    val pressure = value.pressure?.takeIf { value.eligibility in setOf("eligible", "experimental") }
    val fractions = initiativeFractions(value)
    Text("有效窗口 ${pressure?.toString() ?: "缺失"} · 待核 ${value.pending?.toString() ?: "缺失"}")
    when {
        pressure == 0 -> Text("暂无符合条件的起手。", color = Muted)
        pressure != null && fractions == null -> Text("分项与有效窗口数无法核对，比例不可用。", color = Muted)
    }
    var detail by remember { mutableStateOf<String?>(null) }
    listOf(TurnOutcome.KEPT to value.kept, TurnOutcome.EVEN to value.even, TurnOutcome.LOST to value.lost)
        .forEachIndexed { index, (kind, count) ->
            val fraction = fractions?.get(kind)
            val text = if (pressure == null || count == null) "缺失" else "$count 次" + (fraction?.let { " · ${percentage(it)}" }.orEmpty())
            StatBar(kind.label, text, fraction, listOf(CourtGreen, Muted, ColorPressure)[index]) {
                detail = if (pressure != null && fraction != null) {
                    "${kind.label} · $count / $pressure · ${percentage(fraction)}"
                } else "${kind.label} · $text"
            }
        }
    detail?.let { selected ->
        AlertDialog(onDismissRequest = { detail = null }, title = { Text("第三拍明细") },
            text = { Text(selected) }, confirmButton = { TextButton({ detail = null }) { Text("关闭") } })
    }
}

@Composable
private fun <T> ChoiceMenu(label: String, current: String, entries: List<Pair<T, String>>, select: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        BbaOutlinedButton({ open = true }) { Text("$label · $current") }
        DropdownMenu(open, { open = false }) {
            entries.forEach { (value, title) -> DropdownMenuItem(text = { Text(title) }, onClick = { select(value); open = false }) }
        }
    }
}

@Composable
internal fun EvidenceCard(
    window: ReplayWindow, index: Int, session: ReplayControls, expanded: Boolean, onExpand: () -> Unit,
    tactical: Boolean = false,
    showPressure: Boolean = tactical,
    rallyId: String? = null,
) {
    val available = session.canSeekSource(window.endMs)
    val active by remember(window, session) {
        derivedStateOf {
            if (session.track != VideoTrack.SOURCE || session.position > window.endMs) -1
            else window.shots.indexOfLast { session.position >= it.positionMs }
        }
    }
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        if (rallyId != null) Text("回合 $rallyId · 第 ${index + 1} 组 · 起拍 ${clockText(window.shots.first().positionMs)}",
            color = Muted, style = MaterialTheme.typography.labelMedium)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            if (rallyId != null && !available) Text("原片暂不可定位", Modifier.weight(1f), color = Muted)
            else Button({
                if (!expanded) onExpand()
                session.playSourceWindow(window)
            }, enabled = available, modifier = Modifier.weight(1f), contentPadding = PaddingValues(horizontal = 8.dp)) {
                if (window.shots.size > 1) {
                    Icon(Icons.Default.PlayArrow, contentDescription = null, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(4.dp))
                }
                Text(if (rallyId != null) "原片 · ${evidencePlaybackLabel(index, window.shots.size)}"
                    else evidencePlaybackLabel(index, window.shots.size))
            }
            TextButton(onExpand, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Text(if (expanded) "收起逐拍详情" else "展开逐拍详情")
            }
        }
        if (expanded) Text(if (window.shots.size > 1) "点击单拍定位并暂停，整组回放连续查看。"
            else "点击单拍定位并暂停。", color = Muted, style = MaterialTheme.typography.bodySmall)
        if (expanded) window.shots.forEachIndexed { number, (shot, time) ->
            val label = if (tactical) listOf("起手", "对手回应", "第三拍")[number]
                else "第 ${number + 1} 拍"
            ShotRow(label, shot, time, number == active, available, "shot-${number + 1}", showPressure) {
                session.seekReportedShot(time) { window.locationContext(number, LocationOperation.EVIDENCE_SHOT) }
            }
        }
    }
}

internal fun evidencePlaybackLabel(index: Int, count: Int): String = when (count) {
    1 -> "定位第${index + 1}组单拍"
    3 -> "回放第${index + 1}组三拍"
    else -> "回放第${index + 1}组 · ${count}拍"
}

@Composable
private fun ShotRow(
    title: String, shot: Shot, at: Long, active: Boolean, enabled: Boolean, tag: String? = null,
    showPressure: Boolean = true, review: (() -> Unit)? = null, onSeek: () -> Unit,
) {
    var details by rememberSaveable(shot.frame, at) { mutableStateOf(false) }
    val angles = shot.angles.orEmpty()
    Surface(
        onClick = onSeek, modifier = Modifier.fillMaxWidth().then(if (tag == null) Modifier else Modifier.testTag(tag)),
        enabled = enabled, shape = MaterialTheme.shapes.small,
        color = if (active) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainer,
        contentColor = MaterialTheme.colorScheme.onSurface,
        border = BorderStroke(1.dp, if (active) CourtGreen else MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(Modifier.padding(horizontal = 10.dp, vertical = 7.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text("$title · ${shot.stroke ?: "球种待核"}", Modifier.weight(1f),
                    style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
                Column(horizontalAlignment = Alignment.End) {
                    Text(clockText(at), style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace)
                    if (enabled) Text("定位", color = CourtGreen, style = MaterialTheme.typography.labelSmall)
                }
            }
            Text("${sideLabel(shot.side)} · ${sourceLabel(shot.source)}" + if (active) " · 当前" else "",
                color = sideColor(shot.side), style = MaterialTheme.typography.bodySmall)
            if (showPressure) {
                val attention = shot.level == null || shot.level in setOf("被动", "半被动", "待核")
                Text("本拍 ${shot.level ?: "待核"}" + (shot.pressure?.let { " · 拍后 $it" }.orEmpty()),
                    modifier = if (attention) Modifier.background(MaterialTheme.colorScheme.tertiaryContainer,
                        MaterialTheme.shapes.extraSmall).padding(horizontal = 4.dp) else Modifier,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (attention) ColorPressure else MaterialTheme.colorScheme.onSurface)
            }
        }
    }
    review?.let { action ->
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            TextButton(action, contentPadding = PaddingValues(horizontal = 10.dp)) { Text("复核") }
        }
    }
    if (angles.isNotEmpty()) {
        TextButton({ details = !details }, contentPadding = PaddingValues(horizontal = 6.dp)) {
            Text(if (details) "收起二维关节角度" else "查看二维关节角度")
        }
        if (details) angles.forEach { (name, angle) ->
            Text("${angleLabel(name)} ${metricText(angle, "°")}", Modifier.padding(start = 12.dp), color = Muted)
        }
    }
}

private fun angleLabel(name: String): String = when (name) {
    "candidate_left_elbow_angle_deg" -> "左肘"
    "candidate_right_elbow_angle_deg" -> "右肘"
    "candidate_left_shoulder_angle_deg" -> "左肩"
    "candidate_right_shoulder_angle_deg" -> "右肩"
    "candidate_left_knee_angle_deg" -> "左膝"
    "candidate_right_knee_angle_deg" -> "右膝"
    "candidate_trunk_lean_deg" -> "躯干倾角"
    else -> name
}
