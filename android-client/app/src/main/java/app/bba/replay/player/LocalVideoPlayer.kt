package app.bba.replay.player

import android.net.Uri
import androidx.annotation.OptIn
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Tracks
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView

@OptIn(UnstableApi::class)
@Composable
internal fun LocalVideoPlayer(uri: Uri) {
    val context = LocalContext.current.applicationContext
    val owner = LocalLifecycleOwner.current
    val player = remember(uri) { ExoPlayer.Builder(context).setAudioAttributes(movieAudioAttributes(), true).build() }
    var failure by remember(uri) { mutableStateOf(false) }
    var audio by remember(uri) { mutableStateOf(PlaybackAudio.UNKNOWN) }
    var muted by remember(uri) { mutableStateOf(false) }
    DisposableEffect(player) {
        val listener = object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) { failure = true }
            override fun onTracksChanged(tracks: Tracks) { audio = playbackAudio(tracks) }
        }
        player.addListener(listener)
        player.volume = 1f
        player.setMediaItem(MediaItem.fromUri(uri))
        player.prepare()
        onDispose {
            player.removeListener(listener)
            player.release()
        }
    }
    DisposableEffect(player, owner) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) player.pause() }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer) }
    }
    if (failure) Text("手机无法播放这段录像，可尝试由服务器转码。")
    else Column {
        AndroidView(
            factory = { PlayerView(it).also { view ->
                view.setEnableComposeSurfaceSyncWorkaround(true)
                view.player = player
            } },
            modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9),
            onReset = null,
            onRelease = { it.player = null },
            update = { if (it.player !== player) it.player = player },
        )
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            PlaybackAudioControl(audio, muted) {
                muted = !muted
                player.volume = if (muted) 0f else 1f
            }
        }
    }
}
