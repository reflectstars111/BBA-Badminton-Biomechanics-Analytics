package app.bba.replay.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.*
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun RallyReview(report: ReplayReport, rallies: List<Rally>, session: ReplayControls, initialPanel: Int = 0, initialItem: Int = 0) {
    var panel by rememberSaveable { mutableIntStateOf(initialPanel) }
    var selectedRally by rememberSaveable { mutableStateOf<String?>(null) }
    var sideFilter by rememberSaveable { mutableStateOf<String?>(null) }
    var turnSide by rememberSaveable { mutableStateOf<String?>(null) }
    var opener by rememberSaveable { mutableStateOf<String?>(null) }
    var outcome by rememberSaveable { mutableStateOf<TurnOutcome?>(null) }
    var openWindow by rememberSaveable { mutableStateOf<String?>(null) }

    val opposition = remember(report) { report.canReviewOpposition() }
    val showPressure = remember(report) { report.hasOppositionData() }
    val selectedSide = sideFilter.takeIf { it in report.availableSides() }
    LaunchedEffect(opposition) { if (!opposition) panel = 0 }
    Column(Modifier.fillMaxSize()) {
        if (opposition) SecondaryTabRow(selectedTabIndex = panel) {
            listOf("逐回合", "攻防转折").forEachIndexed { index, text ->
                Tab(panel == index, { panel = index }, text = { Text(text) })
            }
        }
        if (opposition && panel == 1) {
            InitiativePanel(report, session, turnSide, { turnSide = it }, opener, { opener = it },
                outcome, { outcome = it }, openWindow, { openWindow = it }, initialItem)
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
            val opened = playing?.id ?: selectedRally
            val list = rememberLazyListState(initialFirstVisibleItemIndex = initialItem)
            val scope = rememberCoroutineScope()
            LaunchedEffect(playing?.id) {
                val current = playing ?: return@LaunchedEffect
                if (session.isPlaying) {
                    val index = rallies.indexOf(current) + 1
                    if (list.layoutInfo.visibleItemsInfo.none { it.index == index }) list.scrollToItem(index)
                }
            }

            LazyColumn(state = list, contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                item("rally-header") {
                    Text(when {
                        session.track != VideoTrack.SOURCE -> "当前播放分析成片 · 点选回合可定位原片"
                        playing == null -> "回合间隔"
                        else -> "原片位置在第 ${rallies.indexOf(playing) + 1} 回合"
                    }, color = Muted)
                    SideFilters(report.availableSides(), selectedSide, { sideFilter = it }, "全部拍次")
                    if (rallies.isEmpty()) Text("暂无可复盘回合。", color = Muted)
                }
                itemsIndexed(rallies, key = { _, rally -> rally.id }) { index, rally ->
                    val isCurrent = playing?.id == rally.id
                    OutlinedCard(Modifier.fillMaxWidth(), colors = CardDefaults.outlinedCardColors(
                        containerColor = if (isCurrent) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface
                    )) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text("第 ${index + 1} 回合" + if (isCurrent) " · 当前" else "",
                                style = MaterialTheme.typography.titleMedium)
                            Text("${clockText(rally.startMs.coerceAtLeast(0))} – ${rally.endMs()?.let(::clockText) ?: "缺失"}",
                                style = MaterialTheme.typography.bodyMedium)
                            val samples = when {
                                rally.events != null -> "${timelines[rally.id].orEmpty().size} 拍"
                                timelines[rally.id].isNullOrEmpty() -> "拍次缺失"
                                else -> "已知 ${timelines[rally.id]?.size} 拍 · 片段"
                            }
                            Text("${rally.durationMs.takeIf { it > 0 }?.let(::clockText) ?: "时长缺失"} · $samples · 未提供回合质量",
                                color = Muted, style = MaterialTheme.typography.bodySmall)
                            OutlinedButton({
                                selectedRally = rally.id
                                session.seekSource(rally.startMs)
                                scope.launch { list.animateScrollToItem(index + 1) }
                            }, enabled = rally.endMs() != null && session.canSeekSource(rally.startMs)) {
                                Text("定位回合")
                            }
                            if (opened == rally.id) {
                                val events = timelines[rally.id].orEmpty()
                                val displayed = events.withIndex().filter { selectedSide == null || it.value.shot.side == selectedSide }
                                if (displayed.isEmpty()) Text("当前筛选暂无可回看的拍次。", color = Muted)
                                displayed.forEach { (number, timed) ->
                                    ShotRow("第 ${number + 1} 拍", timed.shot, timed.ms, timed == highlighted,
                                        session.canSeekSource(timed.ms), showPressure = showPressure, onSeek = { session.seekSource(timed.ms) })
                                }
                                RallyMotion(rally, report.availableSides(), selectedSide)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun RallyMotion(rally: Rally, sides: List<String>, selected: String?) {
    val allowed = sides.filter { selected == null || it == selected }
    val phases = rally.phases.orEmpty().filter { it.side in allowed && !it.phase.isNullOrBlank() }
    if (phases.isNotEmpty()) {
        Text("动作阶段", style = MaterialTheme.typography.titleSmall)
        phases.forEach { phase ->
            val frame = if (phase.startFrame != null && phase.endFrame != null)
                " · 接口帧号 ${phase.startFrame}–${phase.endFrame}" else ""
            Text("${sideLabel(phase.side)} · ${phaseLabel(phase.phase.orEmpty())}$frame", color = Muted)
        }
    }
    val speeds = rally.estimatedSpeeds.orEmpty().filter { it.side in allowed && it.eligibility != "not_eligible" }
    if (speeds.isNotEmpty()) {
        Text("离拍速度 · 实验估计", style = MaterialTheme.typography.titleSmall)
        speeds.forEach { speed ->
            val frame = speed.frame?.let { " · 接口帧号 $it" }.orEmpty()
            Text("${sideLabel(speed.side)} · ${metricText(speed.kmh, "km/h")}$frame", color = Muted)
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
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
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
    report: ReplayReport, session: ReplayControls, side: String?, pickSide: (String?) -> Unit,
    opener: String?, pickOpener: (String?) -> Unit, outcome: TurnOutcome?, pickOutcome: (TurnOutcome?) -> Unit,
    openWindow: String?, pickWindow: (String?) -> Unit,
    initialItem: Int,
) {
    val turns = remember(report) { report.turnEvidence() }
    val sideTurns = turns.filter { side == null || it.side == side }
    val strokes = sideTurns.map { it.opener ?: "待核" }.distinct()
    val byOpener = sideTurns.filter { opener == null || (it.opener ?: "待核") == opener }
    val visible = byOpener.filter { outcome == null || it.outcome == outcome }
    val summary = if (side == null) report.initiative else report.initiativeBySide[side]
    LazyColumn(state = rememberLazyListState(initialFirstVisibleItemIndex = initialItem), contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item("initiative-summary") {
            SectionTitle("第三拍主动权")
            if (report.scope == "dual_side") SideFilters(report.availableSides(), side, { pickSide(it); pickOpener(null) }, "全场")
            InitiativeSummary(summary, if (side == null) "全场" else sideLabel(side))
        }
        if (report.scope == "dual_side") {
            item("initiative-filters") {
                SectionTitle("可回放片段")
                Text("筛选仅应用于以下证据片段。", style = MaterialTheme.typography.bodySmall, color = Muted)
                ChoiceMenu("起手球种", opener ?: "全部", listOf(null to "全部") + strokes.map { it to it }, pickOpener)
                ChoiceMenu("第三拍处境", outcome?.label ?: "全部",
                    listOf(null to "全部") + TurnOutcome.entries.map { it to it.label }, pickOutcome)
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
                Text("${sideLabel(turn.side)} · ${turn.opener ?: "待核"} · 第三拍${turn.outcome.label}",
                    style = MaterialTheme.typography.titleMedium)
                EvidenceCard(turn.replay, index, session, openWindow == turn.replay.id, {
                    pickWindow(if (openWindow == turn.replay.id) null else turn.replay.id)
                }, tactical = true)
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
    Text("${eligibilityLabel(value.eligibility)} · ${value.reason ?: "主动起手、对手受压的窗口"}", color = Muted)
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
            StatBar(kind.label, text, fraction, listOf(Lime, FarColor, ColorPressure)[index]) {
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

private val ColorPressure = androidx.compose.ui.graphics.Color(0xFFEFB388)

@Composable
private fun <T> ChoiceMenu(label: String, current: String, entries: List<Pair<T, String>>, select: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton({ open = true }) { Text("$label · $current") }
        DropdownMenu(open, { open = false }) {
            entries.forEach { (value, title) -> DropdownMenuItem(text = { Text(title) }, onClick = { select(value); open = false }) }
        }
    }
}

@Composable
internal fun EvidenceCard(
    window: ReplayWindow, index: Int, session: ReplayControls, expanded: Boolean, onExpand: () -> Unit,
    tactical: Boolean = false,
    playLabel: String = "回看第 ${index + 1} 组",
    showPressure: Boolean = tactical,
) {
    val available = session.canSeekSource(window.endMs)
    val active by remember(window, session) {
        derivedStateOf {
            if (session.track != VideoTrack.SOURCE || session.position > window.endMs) -1
            else window.shots.indexOfLast { session.position >= it.positionMs }
        }
    }
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({
                if (!expanded) onExpand()
                session.playSourceWindow(window)
            }, enabled = available) { Text(playLabel) }
            TextButton(onExpand) { Text(if (expanded) "收起拍次" else "${window.shots.size} 拍 · 展开") }
        }
        if (expanded) window.shots.forEachIndexed { number, (shot, time) ->
            val label = if (tactical) listOf("第一拍 · 起手端", "第二拍 · 对端回应", "第三拍 · 起手端衔接")[number]
                else "第 ${number + 1} 拍"
            ShotRow(label, shot, time, number == active, available, "shot-${number + 1}", showPressure) { session.seekSource(time) }
        }
    }
}

@Composable
private fun ShotRow(
    title: String, shot: Shot, at: Long, active: Boolean, enabled: Boolean, tag: String? = null,
    showPressure: Boolean = true, onSeek: () -> Unit,
) {
    var details by rememberSaveable(shot.frame, at) { mutableStateOf(false) }
    val angles = shot.angles.orEmpty()
    OutlinedButton(
        onSeek, modifier = Modifier.fillMaxWidth().then(if (tag == null) Modifier else Modifier.testTag(tag)),
        enabled = enabled, colors = ButtonDefaults.outlinedButtonColors(
            containerColor = if (active) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surface,
        ),
    ) {
        Column(Modifier.weight(1f)) {
            Text("$title · ${clockText(at)}")
            Text("${sideLabel(shot.side)} · ${shot.stroke ?: "球种待核"} · ${sourceLabel(shot.source)}",
                style = MaterialTheme.typography.bodySmall)
            if (showPressure) Text("本拍 ${shot.level ?: "待核"}" + (shot.pressure?.let { " · 拍后 $it" }.orEmpty()),
                style = MaterialTheme.typography.bodySmall)
        }
    }
    if (angles.isNotEmpty()) {
        TextButton({ details = !details }) { Text(if (details) "收起二维关节角度" else "查看二维关节角度") }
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
