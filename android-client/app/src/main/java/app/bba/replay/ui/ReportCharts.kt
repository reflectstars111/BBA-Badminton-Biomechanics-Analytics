package app.bba.replay.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient

internal fun chartTitle(name: String) = when {
    "near" in name && "heatmap" in name -> "近端热力图"
    "far" in name && "heatmap" in name -> "远端热力图"
    name == "player_movement_topdown" -> "全场移动轨迹"
    name == "player_standardized_fullcourt_split_compare" -> "近远端站位对比"
    "heatmap" in name -> "球场热力图"
    "track" in name || "trajectory" in name -> "移动轨迹 · $name"
    else -> name
}

@Composable
internal fun ReportChartDialog(chart: ReportChart, client: OkHttpClient, close: () -> Unit) {
    val context = LocalContext.current
    var attempt by remember { mutableIntStateOf(0) }
    var bitmap by remember { mutableStateOf<Bitmap?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var zoom by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }

    LaunchedEffect(chart, attempt) {
        bitmap = null
        error = null
        zoom = 1f
        offset = Offset.Zero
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

    AlertDialog(
        onDismissRequest = close,
        title = { Text(chartTitle(chart.name)) },
        text = {
            val image = bitmap
            Box(Modifier.fillMaxWidth().heightIn(min = 130.dp, max = 360.dp).clipToBounds(), contentAlignment = Alignment.Center) {
                when {
                    image != null -> Image(remember(image) { image.asImageBitmap() }, chartTitle(chart.name),
                        Modifier.fillMaxWidth().heightIn(min = 160.dp, max = 360.dp).pointerInput(image) {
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
                        })
                    error != null -> Text(requireNotNull(error))
                    else -> CircularProgressIndicator()
                }
            }
        },
        confirmButton = { TextButton(close) { Text("关闭") } },
        dismissButton = {
            when {
                error != null -> TextButton({ attempt++ }) { Text("重试") }
                bitmap != null -> TextButton({ zoom = 1f; offset = Offset.Zero }) { Text("重置缩放") }
            }
        },
    )
}
