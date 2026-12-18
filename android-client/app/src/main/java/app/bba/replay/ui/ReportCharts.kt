package app.bba.replay.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import app.bba.replay.data.*
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient

internal fun chartTitle(chart: ReportChart): String {
    val name = chart.name
    val title = when {
        chart.metric == "heatmap" -> "球场热力图"
        chart.metric == "trajectory" && chart.rallyId != null -> "回合移动轨迹"
        chart.metric == "trajectory" -> "移动轨迹"
        name == "player_movement_topdown" -> "全场移动轨迹"
        name == "player_standardized_fullcourt_split_compare" -> "全场站位对比"
        name == "player_near_standardized_halfcourt_heatmap" -> "标准化半场热力图"
        name == "player_far_standardized_halfcourt_heatmap" -> "半场热力图"
        name == "player_rally_001_topdown_trajectory" -> "回合移动轨迹"
        name == "player_smoothing_gain" -> "球员轨迹平滑效果"
        name == "player_track_rows" -> "球员追踪记录"
        name == "shuttle_smoothing_gain" -> "羽毛球轨迹平滑效果"
        name == "shuttle_trajectory_samples" -> "羽毛球轨迹采样"
        name == "shuttle_visible_ratio" -> "羽毛球可见比例"
        name == "shuttle_visible_vs_interpolated" -> "羽毛球可见与插值对比"
        "heatmap" in name -> "球场热力图"
        "track" in name || "trajectory" in name -> "移动轨迹"
        else -> "运动图表"
    }
    return if (chart.side in setOf("near", "far")) "${sideLabel(chart.side)} · $title" else title
}

internal fun chartAttribution(chart: ReportChart): String = listOfNotNull(
    when (chart.side) {
        "near", "far" -> "图表归属 · ${sideLabel(chart.side)}"
        "both" -> "双端"
        "none" -> "非选手指标"
        "unknown" -> "端别未标明"
        else -> null
    },
    chart.rallyId?.let { "回合 $it" } ?: when (chart.scope) {
        "match" -> "全场图表"
        "unknown" -> "报告级图表"
        else -> null
    },
).joinToString(" · ").ifEmpty { "报告级图表 · 端别未标明" }

@Composable
internal fun ReportChartEntry(chart: ReportChart, open: () -> Unit) {
    OutlinedCard(onClick = open, Modifier.fillMaxWidth().padding(top = 6.dp)) {
        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                val title = chartTitle(chart)
                Text(title, style = MaterialTheme.typography.titleSmall)
                Text(chartAttribution(chart), color = Muted, style = MaterialTheme.typography.labelSmall)
                if (title == "运动图表") Text(chart.name, color = Muted, style = MaterialTheme.typography.labelSmall)
            }
            Text("放大查看", color = Lime, style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
internal fun ReportChartDialog(chart: ReportChart, client: OkHttpClient, close: () -> Unit) {
    val context = LocalContext.current
    var attempt by remember(chart) { mutableIntStateOf(0) }
    var bitmap by remember(chart) { mutableStateOf<Bitmap?>(null) }
    var error by remember(chart) { mutableStateOf<String?>(null) }

    LaunchedEffect(chart, attempt) {
        bitmap = null
        error = null
        try {
            val asset = chart.demoAsset
            bitmap = if (asset != null) {
                withContext(Dispatchers.IO) { context.assets.open(asset).use { BitmapFactory.decodeStream(it) } }
            } else {
                val url = chart.url ?: throw ProtocolFailure()
                val api = retrofit(url.toHttpUrl().newBuilder().encodedPath("/").build(), client)
                    .create(PreviewImageApi::class.java)
                api.get(url).bodyOrThrow().use { body ->
                    withContext(Dispatchers.IO) { BitmapFactory.decodeStream(body.byteStream()) }
                }
            } ?: throw IOException("Chart image could not be decoded")
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (problem: Exception) {
            error = failureText(problem)
        }
    }

    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxWidth().padding(16.dp), contentAlignment = Alignment.Center) {
            ChartViewer(chart, bitmap, error, retry = { attempt++ }, close = close, modifier = Modifier.widthIn(max = 480.dp))
        }
    }
}

@Composable
internal fun ChartViewer(
    chart: ReportChart, bitmap: Bitmap?, error: String?, retry: () -> Unit, close: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var zoom by remember(chart, bitmap) { mutableFloatStateOf(1f) }
    var offset by remember(chart, bitmap) { mutableStateOf(Offset.Zero) }
    Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, color = MaterialTheme.colorScheme.surfaceContainer) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(chartTitle(chart), style = MaterialTheme.typography.titleLarge)
            Text(chartAttribution(chart), color = Muted, style = MaterialTheme.typography.labelMedium)
            if (chartTitle(chart) == "运动图表") Text(chart.name, color = Muted, style = MaterialTheme.typography.labelSmall)
            if (chart.demoAsset == "report-demo/heatmap.png") Text("方位图例 · 上方远端 / 下方近端",
                color = Muted, style = MaterialTheme.typography.bodySmall)
            if (chart.demoAsset != null) Text("演示数据 · 内置图表", color = Lime, style = MaterialTheme.typography.labelMedium)
            Box(Modifier.fillMaxWidth().heightIn(min = 140.dp, max = 360.dp).clipToBounds()
                .background(MaterialTheme.colorScheme.surfaceContainerLowest), contentAlignment = Alignment.Center) {
                when {
                    bitmap != null -> Image(remember(bitmap) { bitmap.asImageBitmap() }, chartTitle(chart),
                        Modifier.fillMaxWidth().heightIn(min = 160.dp, max = 360.dp)
                            .aspectRatio(bitmap.width.toFloat() / bitmap.height).pointerInput(bitmap) {
                            detectTransformGestures { _, pan, factor, _ ->
                                zoom = (zoom * factor).coerceIn(1f, 5f)
                                val limitX = size.width * (zoom - 1f) / 2f
                                val limitY = size.height * (zoom - 1f) / 2f
                                offset = Offset((offset.x + pan.x).coerceIn(-limitX, limitX),
                                    (offset.y + pan.y).coerceIn(-limitY, limitY))
                            }
                        }.graphicsLayer {
                            scaleX = zoom
                            scaleY = zoom
                            translationX = offset.x
                            translationY = offset.y
                        }, contentScale = ContentScale.Fit)
                    error != null -> Text(error, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error)
                    else -> CircularProgressIndicator()
                }
            }
            if (bitmap != null) Text("双指缩放 · 拖动查看图中细节", color = Muted, style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                when {
                    error != null -> TextButton(retry) { Text("重试") }
                    bitmap != null -> TextButton({ zoom = 1f; offset = Offset.Zero }) { Text("重置缩放") }
                }
                Button(close) { Text("关闭") }
            }
        }
    }
}
