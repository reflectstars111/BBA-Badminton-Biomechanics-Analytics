package app.bba.replay.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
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
        name == "player_movement_topdown" -> if (chart.scope == "match") "全场移动轨迹" else "移动轨迹"
        name == "player_standardized_fullcourt_split_compare" -> if (chart.scope == "match") "全场站位对比" else "站位对比"
        name == "player_near_standardized_halfcourt_heatmap" -> "标准化半场热力图"
        name == "player_far_standardized_halfcourt_heatmap" -> "半场热力图"
        name == "player_rally_001_topdown_trajectory" -> if (chart.rallyId != null) "回合移动轨迹" else "移动轨迹"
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
        "rally" -> "回合归属未确认"
        "unknown" -> "报告级图表"
        else -> if (chart.side != null) "报告级图表" else null
    },
).joinToString(" · ").ifEmpty { "报告级图表 · 端别未标明" }

@Composable
internal fun ReportChartEntry(chart: ReportChart, open: () -> Unit) {
    val available = !chart.url.isNullOrBlank() || !chart.demoAsset.isNullOrBlank()
    OutlinedCard(onClick = open, Modifier.fillMaxWidth().padding(top = 6.dp), enabled = available) {
        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                val title = chartTitle(chart)
                Text(title, style = MaterialTheme.typography.titleSmall)
                Text(chartAttribution(chart), color = Muted, style = MaterialTheme.typography.labelSmall)
                if (title == "运动图表") Text(chart.name, color = Muted, style = MaterialTheme.typography.labelSmall)
            }
            Text(if (available) "放大查看" else "图片缺失", color = if (available) CourtGreen else Muted,
                style = MaterialTheme.typography.labelMedium)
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
                withContext(Dispatchers.IO) {
                    api.get(url).bodyOrThrow().use { body -> BitmapFactory.decodeStream(body.byteStream()) }
                }
            } ?: throw IOException("Chart image could not be decoded")
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (problem: Exception) {
            error = failureText(problem)
        }
    }

    Dialog(onDismissRequest = close, properties = DialogProperties(
        usePlatformDefaultWidth = false, dismissOnBackPress = true,
    )) {
        Box(Modifier.fillMaxSize().padding(8.dp), contentAlignment = Alignment.Center) {
            ChartViewer(chart, bitmap, error, retry = { attempt++ }, close = close,
                modifier = Modifier.widthIn(max = 960.dp))
        }
    }
}

internal data class ChartFit(val width: Float, val height: Float) {
    fun panLimit(viewportWidth: Float, viewportHeight: Float, zoom: Float) = Offset(
        ((width * zoom - viewportWidth) / 2f).coerceAtLeast(0f),
        ((height * zoom - viewportHeight) / 2f).coerceAtLeast(0f),
    )
}

internal fun fitChart(imageWidth: Int, imageHeight: Int, viewportWidth: Float, viewportHeight: Float): ChartFit {
    val scale = minOf(viewportWidth / imageWidth, viewportHeight / imageHeight)
    return ChartFit(imageWidth * scale, imageHeight * scale)
}

@Composable
internal fun ChartViewer(
    chart: ReportChart, bitmap: Bitmap?, error: String?, retry: () -> Unit, close: () -> Unit,
    modifier: Modifier = Modifier,
) {
    var zoom by remember(chart, bitmap) { mutableFloatStateOf(1f) }
    var offset by remember(chart, bitmap) { mutableStateOf(Offset.Zero) }
    fun changeZoom(value: Float) {
        zoom = value.coerceIn(1f, 5f)
        if (zoom == 1f) offset = Offset.Zero
    }
    Surface(modifier.fillMaxWidth().fillMaxHeight(), shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surfaceContainer) {
        Column(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(chartTitle(chart), style = MaterialTheme.typography.titleLarge,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(chartAttribution(chart), color = Muted, style = MaterialTheme.typography.labelMedium,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
                TextButton(close, contentPadding = PaddingValues(horizontal = 8.dp)) {
                    Icon(Icons.Default.Close, contentDescription = null, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("关闭")
                }
            }
            if (chart.demoAsset == "report-demo/heatmap.png") Text("方位图例 · 上方远端 / 下方近端",
                color = Muted, style = MaterialTheme.typography.bodySmall)
            else if (chartTitle(chart) == "运动图表") Text(chart.name, color = Muted,
                style = MaterialTheme.typography.labelSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (chart.demoAsset != null) Text("演示数据 · 内置图表", color = CourtGreen, style = MaterialTheme.typography.labelSmall)
            BoxWithConstraints(Modifier.fillMaxWidth().weight(1f).clipToBounds()
                .background(MaterialTheme.colorScheme.background), contentAlignment = Alignment.Center) {
                when {
                    bitmap != null -> {
                        val density = LocalDensity.current
                        val viewportWidth = with(density) { maxWidth.toPx() }
                        val viewportHeight = with(density) { maxHeight.toPx() }
                        val fit = fitChart(bitmap.width, bitmap.height, viewportWidth, viewportHeight)
                        fun clamp(value: Offset, scale: Float): Offset {
                            val limit = fit.panLimit(viewportWidth, viewportHeight, scale)
                            return Offset(value.x.coerceIn(-limit.x, limit.x), value.y.coerceIn(-limit.y, limit.y))
                        }
                        LaunchedEffect(viewportWidth, viewportHeight, zoom) { offset = clamp(offset, zoom) }
                        val transform = rememberTransformableState { factor, pan, _ ->
                            val next = (zoom * factor).coerceIn(1f, 5f)
                            offset = clamp(offset + pan, next)
                            zoom = next
                        }
                        Box(Modifier.fillMaxSize().transformable(transform, canPan = { zoom > 1f }),
                            contentAlignment = Alignment.Center) {
                            Image(remember(bitmap) { bitmap.asImageBitmap() }, chartTitle(chart),
                                Modifier.size(with(density) { fit.width.toDp() }, with(density) { fit.height.toDp() })
                                    .graphicsLayer {
                                        scaleX = zoom
                                        scaleY = zoom
                                        translationX = offset.x
                                        translationY = offset.y
                                    }, contentScale = ContentScale.Fit)
                        }
                    }
                    error != null -> Text(error, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error)
                    else -> CircularProgressIndicator()
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically) {
                when {
                    error != null -> TextButton(retry) { Text("重试") }
                    bitmap != null -> {
                        TextButton({ changeZoom(zoom - .5f) }, enabled = zoom > 1f) { Text("缩小") }
                        Text("${(zoom * 100).toInt()}%", style = MaterialTheme.typography.labelMedium)
                        TextButton({ changeZoom(zoom + .5f) }, enabled = zoom < 5f) { Text("放大") }
                        TextButton({ changeZoom(1f) }, enabled = zoom != 1f) { Text("重置") }
                    }
                }
            }
        }
    }
}
