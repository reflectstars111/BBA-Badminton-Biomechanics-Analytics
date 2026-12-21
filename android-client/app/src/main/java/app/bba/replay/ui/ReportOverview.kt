package app.bba.replay.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.clickable
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.clockText
import okhttp3.OkHttpClient

internal fun sideColor(side: String?) = when (side) {
    "near" -> CourtGreen
    "far" -> FarColor
    else -> Muted
}

@Composable
internal fun ReportOverview(report: ReplayReport, duration: Long?, mediaClient: OkHttpClient,
    initialItem: Int = 0, onChartOpen: () -> Unit = {}, browseRally: ((String) -> Unit)? = null) {
    var detail by remember { mutableStateOf<String?>(null) }
    var expandedSummary by rememberSaveable { mutableStateOf(false) }
    val sides = report.availableSides()
    val activePlayers = remember(report) { report.players.filter { it.side in sides } }
    val stats = remember(report) { rallyStats(report.rallies) }
    val validRallies = remember(report) { report.rallies.filter { it.endMs() != null }.sortedBy(Rally::startMs) }
    val charts = remember(report) { report.chartGroups() }
    val orderedRallies = remember(report) { report.rallies.sortedBy(Rally::startMs) }
    var chooseRally by remember { mutableStateOf(false) }
    var chart by remember { mutableStateOf<ReportChart?>(null) }

    LazyColumn(state = rememberLazyListState(initialFirstVisibleItemIndex = initialItem), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(15.dp)) {
        item("summary") {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                SectionTitle("比赛概览")
                Spacer(Modifier.weight(1f))
                Text(scopeLabel(report.scope), color = CourtGreen, style = MaterialTheme.typography.labelMedium)
            }
            Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SummaryMetric("有效回合", stats.count.toString(), Modifier.weight(1f).fillMaxHeight())
                SummaryMetric("平均时长", summaryDuration(stats.averageMs), Modifier.weight(1f).fillMaxHeight())
                SummaryMetric("最长时长", summaryDuration(stats.longestMs), Modifier.weight(1f).fillMaxHeight())
            }
            if (browseRally != null && validRallies.isNotEmpty()) TextButton({
                browseRally(validRallies.first().id)
            }, Modifier.fillMaxWidth()) { Text("查看回合与观测完整性") }
            TextButton({ expandedSummary = !expandedSummary }, Modifier.fillMaxWidth(),
                contentPadding = PaddingValues(vertical = 4.dp)) {
                Text(if (expandedSummary) "收起比赛详情" else "展开比赛详情")
            }
            if (expandedSummary) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                    Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                        Text("原片 ${duration?.let(::clockText) ?: "时长待加载"}")
                        Text("回合总时长 ${stats.totalMs?.let(::clockText) ?: "缺失"}")
                        Text("平均 ${stats.averageMs?.let(::clockText) ?: "缺失"} · 最长 ${stats.longestMs?.let(::clockText) ?: "缺失"}")
                        if (report.calibration == "validated") Text("场地标定已验证", color = Muted)
                        if (report.identityConfirmed == false) Text("选手按场地端显示 · 身份未确认", color = Muted)
                    }
                }
            }
        }
        item("movement") {
            SectionTitle("球员移动")
            report.players.filter { it.side !in sides && !it.reason.isNullOrBlank() }.forEach {
                Text("${sideLabel(it.side)} · 不可分析 · ${it.reason}", color = Muted)
            }
            if (activePlayers.isEmpty()) {
                MessageCard("暂无可用球员移动数据。")
            } else {
                activePlayers.forEach { player ->
                    val note = player.reason?.let { " · $it" }.orEmpty()
                    Text("${sideLabel(player.side)} · ${eligibilityLabel(player.eligibility)}$note", color = sideColor(player.side))
                }
                MovementMetric("移动距离", "m", activePlayers, PlayerMetric::distance) { detail = it }
                MovementMetric("平均速度", "m/s", activePlayers, PlayerMetric::averageSpeed) { detail = it }
                MovementMetric("最高速度", "m/s", activePlayers, PlayerMetric::maximumSpeed) { detail = it }
                MovementMetric("追踪覆盖率", "%", activePlayers, PlayerMetric::coverage, fraction = true) { detail = it }
            }
        }
        item("strokes") { StrokeChart(report, onDetail = { detail = it }) }
        item("duration") {
            SectionTitle("回合时长趋势")
            if (validRallies.isEmpty()) Text("暂无可用回合时长。", color = Muted)
            else Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                LazyRow(contentPadding = PaddingValues(12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    itemsIndexed(validRallies, key = { _, rally -> rally.id }) { index, rally ->
                        val fraction = rally.durationMs.toDouble() / (stats.longestMs ?: rally.durationMs)
                        Column(Modifier.width(64.dp).clickable(role = Role.Button) {
                            detail = "第 ${index + 1} 回合\n${clockText(rally.startMs)} – ${clockText(requireNotNull(rally.endMs()))}\n时长 ${clockText(rally.durationMs)}"
                        }, horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(summaryDuration(rally.durationMs), style = MaterialTheme.typography.labelMedium)
                            Box(Modifier.fillMaxWidth().height(76.dp), contentAlignment = Alignment.BottomCenter) {
                                Box(Modifier.width(24.dp).fillMaxHeight(fraction.toFloat())
                                    .clip(RoundedCornerShape(topStart = 4.dp, topEnd = 4.dp)).background(FarColor))
                            }
                            HorizontalDivider()
                            Text("第 ${index + 1} 回合", Modifier.padding(top = 4.dp), style = MaterialTheme.typography.labelSmall)
                        }
                    }
                }
            }
        }
        item("shuttle") {
            SectionTitle("羽毛球与动作")
            Text("羽毛球画面平均速度 ${metricText(report.shuttleAvgPxS, "px/s")}")
            val speedCount = report.rallies.sumOf { rally -> rally.estimatedSpeeds.orEmpty().count {
                it.kmh?.isFinite() == true && it.eligibility != "not_eligible" && it.side in sides
            } }
            val angles = report.rallies.any { rally -> report.eventsFor(rally).any {
                !it.angles.isNullOrEmpty() && it.side in sides
            } }
            val phases = report.rallies.any { rally -> rally.phases.orEmpty().any { it.side in sides } }
            if (speedCount > 0) Text("实验离拍速度共 $speedCount 条 · km/h · 在回合详情查看", color = Muted)
            if (angles || phases) Text("二维关节角度与动作阶段见可用回合详情。", color = Muted)
        }
        item("charts") {
            SectionTitle("运动图表 · 共 ${charts.total} 张")
            Text("概览 ${charts.overview.size} 张 · 回合专属 ${charts.rallyTotal} 张", color = Muted)
            if (report.hasUnassignedCharts()) {
                Text("图表未标明近端或远端，暂不展示。", color = Muted)
            }
            if (charts.byRally.isNotEmpty() && browseRally != null) BbaOutlinedButton({
                if (charts.byRally.size == 1) browseRally(charts.byRally.keys.single()) else chooseRally = true
            }, Modifier.fillMaxWidth()) { Text("查看回合专属图表") }
            if (charts.total == 0 && !report.hasUnassignedCharts())
                Text("当前分析范围暂无运动图表。", color = Muted)
            charts.overview.forEach { item -> ReportChartEntry(item) { onChartOpen(); chart = item } }
        }
    }
    detail?.let { value ->
        AlertDialog(onDismissRequest = { detail = null }, title = { Text("统计明细") },
            text = { Text(value) }, confirmButton = { TextButton({ detail = null }) { Text("关闭") } })
    }
    if (chooseRally && browseRally != null) AlertDialog(onDismissRequest = { chooseRally = false },
        title = { Text("选择回合") }, text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                orderedRallies.forEachIndexed { index, rally ->
                    charts.byRally[rally.id]?.let { entries ->
                        TextButton({ chooseRally = false; browseRally(rally.id) }, Modifier.fillMaxWidth()) {
                            Text("${rallyDisplayLabel(index, rally.id)} · ${entries.size} 张")
                        }
                    }
                }
            }
        }, confirmButton = { TextButton({ chooseRally = false }) { Text("关闭") } })
    chart?.takeIf { it in charts.overview }?.let { ReportChartDialog(it, mediaClient) { chart = null } }
}

private fun summaryDuration(ms: Long?): String =
    ms?.let {
        if (it >= 60_000L) "${it / 60_000}分${decimal((it % 60_000) / 1000.0)}秒"
        else "${decimal(it / 1000.0)}秒"
    } ?: "缺失"

@Composable
private fun SummaryMetric(label: String, value: String, modifier: Modifier) {
    Card(modifier, colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = Muted)
            Text(value, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun MovementMetric(
    label: String, unit: String, players: List<PlayerMetric>, value: (PlayerMetric) -> Double?,
    fraction: Boolean = false, onDetail: (String) -> Unit,
) {
    val values = players.map { player ->
        value(player)?.takeIf { it.isFinite() && it >= 0 && (!fraction || it <= 1) && player.eligibility != "not_eligible" }
    }
    val largest = movementBarScale(players.map(PlayerMetric::side), values, fraction)
    Card(Modifier.fillMaxWidth().padding(top = 8.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
            Text("$label · $unit", style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            players.zip(values).forEach { (player, measured) ->
                val formatted = when {
                    player.eligibility == "not_eligible" -> "不可分析"
                    measured == null -> "缺失"
                    fraction -> percentage(measured)
                    else -> metricText(measured, unit)
                }
                StatBar(sideLabel(player.side), formatted,
                    if (measured != null && largest != null) {
                        if (largest > 0) measured / largest else 0.0
                    } else null,
                    sideColor(player.side)) {
                    onDetail("$label · ${sideLabel(player.side)}\n$formatted" + (player.reason?.let { "\n$it" }.orEmpty()))
                }
            }
        }
    }
}

internal fun movementBarScale(sides: List<String>, values: List<Double?>, fraction: Boolean): Double? =
    if (fraction) 1.0
    else values.filterNotNull().maxOrNull()
        ?.takeIf { sides.zip(values).filter { it.second != null }.map { it.first }.distinct().size >= 2 }

@Composable
private fun StrokeChart(report: ReplayReport, onDetail: (String) -> Unit) {
    val sides = report.availableSides()
    var selection by rememberSaveable { mutableStateOf("all") }
    var percentages by rememberSaveable { mutableStateOf(false) }
    val known = report.strokes.filter { it.side in sides || (sides.size == 2 && it.side == null) }
    SectionTitle("球种分布")
    if (known.isEmpty()) {
        Text("暂无可用球种统计。", color = Muted)
        return
    }

    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (sides.size > 1) FilterChip(selection == "all", { selection = "all" }, label = { Text("双端合计") })
        sides.forEach { side ->
            FilterChip(selection == side || sides.size == 1, { selection = side }, label = { Text(sideLabel(side)) })
        }
        FilterChip(percentages, { percentages = !percentages }, label = { Text(if (percentages) "显示占比" else "显示次数") })
    }
    val groups = known.filter { it.side == selection || selection !in sides }.groupBy { it.label ?: "待核" }
        .map { (stroke, counts) ->
            Triple(stroke, counts.sumOf { it.confirmed.toLong() }, counts.sumOf { it.pending.toLong() })
        }.sortedByDescending { it.second + it.third }
    val confirmed = groups.sumOf { it.second }
    val pending = groups.sumOf { it.third }
    val max = groups.maxOfOrNull { maxOf(it.second, it.third) }?.takeIf { it > 0 } ?: 1
    Text("已确认 $confirmed · 候选与待核 $pending", color = Muted)
    if (groups.isEmpty()) Text("此场地端暂无球种统计。", color = Muted)

    groups.forEach { (stroke, yes, wait) ->
        Text(stroke, Modifier.padding(top = 9.dp), style = MaterialTheme.typography.titleMedium)
        listOf(Triple("已确认", yes, confirmed), Triple("候选与待核", wait, pending)).forEachIndexed { index, (label, count, denominator) ->
            val portion = if (denominator > 0) count.toDouble() / denominator else null
            val amount = if (percentages) portion?.let(::percentage) ?: "无可用占比" else "$count 次"
            StatBar(label, amount, if (percentages) portion else count.toDouble() / max,
                if (index == 0) CourtGreen else ColorPressure) {
                onDetail("$stroke · $label\n$count 次 / $denominator 次\n" +
                    (portion?.let(::percentage) ?: "无可用占比"))
            }
        }
    }
}

@Composable
internal fun SectionTitle(text: String) =
    Text(text, Modifier.padding(bottom = 6.dp), style = MaterialTheme.typography.titleLarge)

@Composable
internal fun StatBar(label: String, value: String, fraction: Double?, color: Color, onClick: () -> Unit) {
    val rail = MaterialTheme.colorScheme.surfaceContainerHighest
    Column(Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onClick)
        .padding(vertical = 5.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
            Text(value, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
        }
        if (fraction != null) Canvas(Modifier.fillMaxWidth().padding(top = 4.dp).height(5.dp)) {
            drawRect(rail)
            drawRect(color, size = Size(size.width * fraction.coerceIn(0.0, 1.0).toFloat(), size.height))
        }
    }
}
