package app.bba.replay.player

import android.content.Context
import android.graphics.Color
import android.view.LayoutInflater
import androidx.annotation.OptIn
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color as ComposeColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.SeekParameters
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.ui.PlayerView
import app.bba.replay.R
import kotlinx.coroutines.delay
import okhttp3.OkHttpClient
import java.util.Locale

internal class ReplaySession(val player: ExoPlayer) {
    var position by mutableLongStateOf(0L)
        private set
    var duration by mutableLongStateOf(C.TIME_UNSET)
        private set
    var isPlaying by mutableStateOf(false)
        private set
    var hasPlaybackIntent by mutableStateOf(false)
        private set
    var buffering by mutableStateOf(true)
        private set
    var videoRendered by mutableStateOf(false)
        private set
    var failed by mutableStateOf(false)
        private set
    var speed by mutableFloatStateOf(1f)
        private set
    private var stopAt: Long? = null

    val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) { sync() }
        override fun onRenderedFirstFrame() { videoRendered = true }
        override fun onPlayerError(error: PlaybackException) {
            stopAt = null
            failed = true
        }
    }

    fun sync() {
        position = player.currentPosition.coerceAtLeast(0)
        duration = player.duration
        buffering = player.playbackState == Player.STATE_BUFFERING
        isPlaying = player.isPlaying
        hasPlaybackIntent = player.playWhenReady && player.playbackState != Player.STATE_ENDED
    }

    fun tick() {
        sync()
        val end = stopAt ?: return
        if (position >= end || player.playbackState == Player.STATE_ENDED) seekPaused(end)
    }

    fun pause() {
        stopAt = null
        player.pause()
        sync()
    }

    fun seekPaused(target: Long) {
        pause()
        player.seekTo(target)
        sync()
    }

    fun playWindow(window: ReplayWindow) {
        seekPaused(window.preRollMs)
        stopAt = window.endMs
        player.play()
        sync()
    }

    fun togglePlayback() {
        if (hasPlaybackIntent) {
            pause()
        } else {
            if (player.playbackState == Player.STATE_ENDED) player.seekTo(0)
            player.play()
            sync()
        }
    }

    fun changeSpeed() {
        speed = when (speed) { 1f -> .5f; .5f -> 1.5f; else -> 1f }
        player.setPlaybackSpeed(speed)
    }

    fun retry() {
        failed = false
        pause()
        player.prepare()
    }
}

@OptIn(UnstableApi::class)
@Composable
internal fun rememberReplaySession(
    url: String,
    client: OkHttpClient,
    restoredPosition: Long,
    onSave: (Long) -> Unit,
): ReplaySession {
    val context = LocalContext.current.applicationContext
    val owner = LocalLifecycleOwner.current
    val save by rememberUpdatedState(onSave)
    val session = remember(context, url, client) { ReplaySession(createPlayer(context, client)) }

    DisposableEffect(session, owner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) {
                session.pause()
                save(session.position)
            }
        }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer) }
    }

    DisposableEffect(session) {
        val player = session.player
        player.addListener(session.listener)
        player.setMediaItem(MediaItem.fromUri(url), restoredPosition)
        player.prepare()
        onDispose {
            save(player.currentPosition.coerceAtLeast(0))
            player.removeListener(session.listener)
            player.release()
        }
    }

    LaunchedEffect(session) {
        while (true) {
            session.tick()
            delay(if (session.isPlaying) 20 else 150)
        }
    }
    return session
}

@OptIn(UnstableApi::class)
private fun createPlayer(context: Context, client: OkHttpClient): ExoPlayer =
    ExoPlayer.Builder(context)
        .setMediaSourceFactory(DefaultMediaSourceFactory(OkHttpDataSource.Factory(client)))
        .build()
        .apply { setSeekParameters(SeekParameters.EXACT) }

@OptIn(UnstableApi::class)
@Composable
internal fun ReplayPlayer(session: ReplaySession, fullscreen: Boolean, onFullscreen: () -> Unit) {
    var drag by remember(session) { mutableStateOf<Float?>(null) }
    val duration = session.duration
    Column(Modifier.fillMaxWidth().background(ComposeColor(0xFF101A16))) {
        Box(
            if (fullscreen) Modifier.weight(1f).fillMaxWidth().background(ComposeColor.Black)
            else Modifier.fillMaxWidth().aspectRatio(16f / 9).background(ComposeColor.Black),
            contentAlignment = Alignment.Center,
        ) {
            AndroidView(
                factory = { context ->
                    (LayoutInflater.from(context).inflate(R.layout.replay_surface, null) as PlayerView).apply {
                        useController = false
                        setShutterBackgroundColor(Color.BLACK)
                        player = session.player
                    }
                },
                modifier = Modifier.fillMaxSize().testTag(if (session.videoRendered) "video-rendered" else "video"),
                onReset = null,
                onRelease = { it.player = null },
                update = { it.player = session.player },
            )
            when {
                session.failed -> Button(session::retry) { Text("视频无法播放，重试") }
                session.buffering || !session.videoRendered -> CircularProgressIndicator(Modifier.size(30.dp))
            }
        }
        if (duration > 0) {
            Slider(
                value = drag ?: session.position.toFloat().coerceIn(0f, duration.toFloat()),
                valueRange = 0f..duration.toFloat(),
                onValueChange = {
                    if (drag == null) session.pause()
                    drag = it
                },
                onValueChangeFinished = {
                    drag?.let { session.seekPaused(it.toLong()) }
                    drag = null
                },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 14.dp).testTag("video-slider"),
                enabled = !session.failed,
            )
        }
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 2.dp),
            verticalAlignment = Alignment.CenterVertically) {
            TextButton(session::togglePlayback, enabled = !session.failed && duration > 0) {
                Text(if (session.hasPlaybackIntent) "暂停" else "播放")
            }
            Text(clockText(drag?.toLong() ?: session.position),
                modifier = Modifier.weight(1f).testTag("video-position"),
                style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace, maxLines = 1)
            TextButton(session::changeSpeed, enabled = duration > 0 && !session.failed) { Text("${session.speed}×") }
            TextButton(onFullscreen) { Text(if (fullscreen) "退出全屏" else "全屏") }
        }
    }
}

internal fun clockText(ms: Long): String =
    String.format(Locale.ROOT, "%d:%02d.%03d", ms / 60_000, ms / 1000 % 60, ms % 1000)
