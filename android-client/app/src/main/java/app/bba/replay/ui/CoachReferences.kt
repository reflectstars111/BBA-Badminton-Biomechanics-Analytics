package app.bba.replay.ui

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.resolveEvidence
import java.net.URI

internal data class CoachReference(val title: String, val url: String, val page: String?)
internal data class CoachText(val body: String, val references: List<CoachReference>)

// Public teaching documents named by court_knowledge.py in the integration reference.
private val publicDocuments = mapOf(
    "sfbadminton.tenniscity.org" to "/wp-content/uploads/sites/29/2020/03/bwf_coach_education_coaches_manual_l1-2nd-edition-midres.pdf",
    "www.badminton.org.au" to "/wp-content/uploads/2022/11/1.-BWF-ST-Teachers-Manual_Inclusivity_ENGLISH.pdf",
    "tyxy.yzpc.edu.cn" to "/2022/1213/c939a51637/page.htm",
)

internal fun publicCoachReference(title: String, url: String): CoachReference? {
    val uri = runCatching { URI(url) }.getOrNull() ?: return null
    if (uri.scheme != "https" || uri.rawUserInfo != null || uri.port !in listOf(-1, 443) ||
        uri.rawQuery != null || publicDocuments[uri.host] != uri.rawPath || uri.host == null) return null
    val fragment = uri.rawFragment
    if (fragment != null && (!uri.rawPath.endsWith(".pdf") || !fragment.matches(Regex("page=[1-9][0-9]*")))) return null
    return CoachReference(title, url, fragment?.removePrefix("page="))
}

internal fun plainCoachText(text: String): String = text.lineSequence().joinToString("\n") {
    it.replace(Regex("^#{1,6}\\s+"), "").replace("**", "").replace("&#x27;", "'")
        .replace("&quot;", "\"").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
}

internal fun coachText(text: String): CoachText {
    val references = mutableListOf<CoachReference>()
    val links = Regex("\\[([^\\]\\r\\n]+)]\\(([^\\s)]+)\\)")
    val body = plainCoachText(text).lineSequence().mapNotNull { line ->
        val referenceLine = line.trimStart().let { it.startsWith("参考") || it.startsWith("资料来源") ||
            it.startsWith("引用") || it.startsWith("[") || it.startsWith("- [") }
        val remaining = links.replace(line) { match ->
            val title = match.groupValues[1]
            val reference = publicCoachReference(title, match.groupValues[2])
            if (reference != null) {
                references += reference
                if (referenceLine) "" else title
            } else "$title（链接未开放）"
        }
        if (referenceLine && remaining.trimStart().replace(Regex("^(参考资料|参考|资料来源|引用)"), "")
                .all { it.isWhitespace() || it in "：:；;、，,。.-" } && links.containsMatchIn(line)) null else remaining
    }.joinToString("\n").trim()
    return CoachText(body, references.distinctBy { it.url })
}

internal fun coachReplayWindows(report: ReplayReport, answer: CoachAnswer, duration: Long?) =
    answer.evidence.distinctBy(Evidence::id).filter(report::canShowEvidence).mapNotNull { clip ->
        resolveEvidence(clip, report.rallies, duration)?.let { clip to it }
    }

internal fun coachReplayGuidance(playable: Int, resolved: Int, supplied: Int): String = when {
    playable > 0 -> "原片回放 · $playable 组，点击下方绿色按钮。"
    supplied == 0 -> "原片回放 · 暂无结构化视频证据。"
    resolved == 0 -> "原片回放 · 证据缺少可定位的回合或时间。"
    else -> "原片回放 · 当前原片暂不可定位。"
}

internal const val ORIGINAL_REPLAY_CUE = "下方可回看原片。"

@Composable
internal fun CoachAnswerText(content: CoachText, replayGuidance: String) {
    val hasCue = content.body.contains(ORIGINAL_REPLAY_CUE)
    SelectionContainer {
        Text(content.body.replace(ORIGINAL_REPLAY_CUE, replayGuidance).ifBlank { "暂无教练回答。" })
    }
    if (content.references.isNotEmpty()) CoachReferenceList(content.references)
    if (!hasCue) Text(replayGuidance, color = Muted, style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun CoachReferenceList(references: List<CoachReference>) {
    val context = LocalContext.current
    var notice by remember(references) { mutableStateOf<String?>(null) }
    Text("参考资料", style = MaterialTheme.typography.titleSmall)
    references.forEach { reference ->
        OutlinedCard(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(10.dp)) {
                Text(reference.title, style = MaterialTheme.typography.bodyMedium)
                reference.page?.let { Text("PDF 第 $it 页", color = Muted, style = MaterialTheme.typography.labelSmall) }
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton({
                        val public = publicCoachReference(reference.title, reference.url)
                        if (public != null) try {
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(public.url)).addCategory(Intent.CATEGORY_BROWSABLE))
                            notice = null
                        } catch (_: ActivityNotFoundException) {
                            notice = "没有可用的浏览器，可复制链接。"
                        } catch (_: SecurityException) {
                            notice = "无法打开资料，可复制链接。"
                        } catch (_: RuntimeException) {
                            notice = "无法启动浏览器，可复制链接。"
                        }
                    }) { Text("打开资料") }
                    TextButton({
                        val public = publicCoachReference(reference.title, reference.url)
                        if (public != null) {
                            val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                            if (clipboard != null) {
                                clipboard.setPrimaryClip(ClipData.newPlainText(public.title, public.url))
                                notice = "公开资料链接已复制。"
                            } else notice = "暂时无法复制链接。"
                        }
                    }) { Text("复制链接") }
                }
            }
        }
    }
    notice?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
}
