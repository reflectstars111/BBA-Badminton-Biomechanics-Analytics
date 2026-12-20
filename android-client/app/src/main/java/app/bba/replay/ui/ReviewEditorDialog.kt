package app.bba.replay.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.clockText
import app.bba.replay.player.sourceMs

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ReviewEditorDialog(
    report: ReplayReport, editor: ReviewEditor, busy: Boolean, unavailable: String?,
    edit: (ReviewDraft) -> Unit, confirm: (Boolean) -> Unit, close: () -> Unit,
    submit: () -> Unit, check: () -> Unit,
) {
    val draft = editor.draft
    val validation = draft.check(report)
    val action = validation.action
    val rally = report.reviewRally(draft.rallyId)
    val original = report.reviewShot(draft.rallyId, draft.targetFrame)
    val enabled = !busy && unavailable == null
    val height = (LocalConfiguration.current.screenHeightDp * .58f).dp
    AlertDialog(
        onDismissRequest = { if (!busy) close() },
        title = { Text(if (editor.previewOnly) "复核预览 · 不保存" else "逐拍复核") },
        text = {
            Column(Modifier.heightIn(max = height).verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(9.dp)) {
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                Text("报告版本 ${report.revision}", color = Muted, style = MaterialTheme.typography.bodySmall)
                if (editor.previewOnly) Text("构造样例，仅体验编辑和变更摘要。", color = CourtGreen)
                if (draft.op == ReviewOp.UNDO) {
                    Text("撤销整份报告最后一次复核，可能涉及其他回合。")
                } else {
                    Text("回合 ${draft.rallyId ?: "缺失"} · 回合内帧 ${draft.targetFrame?.toString() ?: draft.frameInput.ifBlank { "待填写" }}")
                    if (original != null && rally != null) {
                        val time = sourceMs(rally.startMs, original.offsetMs, rally.durationMs)
                        Text("原片时间 ${time?.let(::clockText) ?: "未提供"}", color = Muted)
                        Text("当前击球 · ${sideLabel(original.side)} / ${original.stroke ?: "待核"} / ${sourceLabel(original.source)}")
                        Text("本拍处境（只读） · ${original.level ?: "待核"}", color = Muted)
                        Text("当前拍后主动权 · ${original.pressure ?: "未提供"}", color = Muted)
                    } else if (draft.op == ReviewOp.ADD) {
                        Text("输入回合内帧号（${rally?.reviewFrameCount()?.let { "0–${it - 1}" } ?: "边界缺失"}）。补拍原片时刻由服务端计算。", color = Muted)
                    } else Text("当前报告已没有可核对的目标拍次。", color = MaterialTheme.colorScheme.error)
                }
                if (editor.confirming && action != null) {
                    HorizontalDivider()
                    Text("变更摘要", style = MaterialTheme.typography.titleMedium)
                    Text(when (draft.op) {
                        ReviewOp.CONFIRM -> "确认回合 ${action.rallyId} 的第 ${action.frame} 帧\n场地端 ${sideLabel(original?.side)} → ${sideLabel(action.side)}\n球种 ${original?.stroke ?: "待核"} → ${action.stroke}\n拍后主动权 ${original?.pressure ?: "未提供"} → ${action.pressure}"
                        ReviewOp.ADD -> "补拍 · 回合 ${action.rallyId} 第 ${action.frame} 帧\n${sideLabel(action.side)} · ${action.stroke}\n拍后主动权 ${action.pressure}"
                        ReviewOp.PRESSURE -> "仅更新回合 ${action.rallyId} 第 ${action.frame} 帧的拍后主动权\n${original?.pressure ?: "未提供"} → ${action.pressure}"
                        ReviewOp.EXCLUDE -> "从报告移出回合 ${action.rallyId} 第 ${action.frame} 帧的击球。"
                        ReviewOp.UNDO -> "撤销整份报告最后一次复核操作。"
                    })
                    Text(if (editor.previewOnly) "关闭后不会保存任何修改。" else "确认后将提交并更新这份报告。", color = Muted)
                } else if (draft.op != ReviewOp.UNDO) {
                    if (draft.op != ReviewOp.ADD) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf(ReviewOp.CONFIRM, ReviewOp.PRESSURE, ReviewOp.EXCLUDE).forEach { op ->
                            FilterChip(draft.op == op, { edit(draft.copy(op = op)) }, label = { Text(op.label) }, enabled = enabled)
                        }
                    }
                    if (draft.op == ReviewOp.ADD) OutlinedTextField(draft.frameInput,
                        { edit(draft.copy(frameInput = it.filter(Char::isDigit).take(19))) },
                        Modifier.fillMaxWidth(), label = { Text("回合内帧号") }, singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), enabled = enabled)
                    if (draft.op in setOf(ReviewOp.CONFIRM, ReviewOp.ADD)) {
                        Text("击球方")
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            report.availableSides().forEach { side ->
                                FilterChip(draft.side == side, { edit(draft.copy(side = side)) },
                                    label = { Text(sideLabel(side)) }, enabled = enabled)
                            }
                        }
                        Text("球种")
                        ReviewChoice(draft.stroke, "请选择球种", reviewStrokes, enabled) { edit(draft.copy(stroke = it)) }
                    }
                    if (draft.op != ReviewOp.EXCLUDE) {
                        Text("拍后主动权")
                        ReviewChoice(draft.pressure, "请选择拍后主动权", reviewPressures, enabled) { edit(draft.copy(pressure = it)) }
                    }
                }
                if (validation.issue != null && !editor.confirming) Text(validation.issue, color = Muted, style = MaterialTheme.typography.bodySmall)
                editor.message?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                unavailable?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = {
            if (editor.needsCheck) Button(check, enabled = enabled) { Text("刷新报告核对") }
            else if (editor.confirming) Button(submit, enabled = enabled && action != null) {
                Text(if (editor.previewOnly) "关闭预览" else "确认更新报告")
            } else Button({ confirm(true) }, enabled = enabled && action != null) { Text("查看变更摘要") }
        },
        dismissButton = {
            Row {
                if (editor.confirming) TextButton({ confirm(false) }, enabled = !busy) { Text("返回修改") }
                TextButton(close, enabled = !busy) { Text("取消") }
            }
        },
    )
}

@Composable
private fun ReviewChoice(selected: String?, hint: String, entries: List<String>, enabled: Boolean, choose: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        BbaOutlinedButton({ open = true }, Modifier.fillMaxWidth(), enabled = enabled) { Text(selected ?: hint) }
        DropdownMenu(open, { open = false }) {
            entries.forEach { entry -> DropdownMenuItem({ Text(entry) }, onClick = { choose(entry); open = false }) }
        }
    }
}
