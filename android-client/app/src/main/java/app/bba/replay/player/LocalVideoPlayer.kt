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
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView

@OptIn(UnstableApi::class)
@Composable
internal fun LocalVideoPlayer(uri: Uri) {
    val context = LocalContext.current.applicationContext
    val owner = LocalLifecycleOwner.current
    val player = remember(uri) { ExoPlayer.Builder(context).build() }
    var failure by remember(uri) { mutableStateOf(false) }
    DisposableEffect(player, owner) {
        val listener = object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) { failure = true }
        }
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) player.pause() }
        owner.lifecycle.addObserver(observer)
        player.addListener(listener)
        player.setMediaItem(MediaItem.fromUri(uri))
        player.prepare()
        onDispose {
            owner.lifecycle.removeObserver(observer)
            player.removeListener(listener)
            player.release()
        }
    }
    if (failure) Text("手机无法播放这段录像，可尝试由服务器转码。")
    else AndroidView(
        factory = { PlayerView(it).also { view -> view.player = player } },
        modifier = Modifier.fillMaxWidth().aspectRatio(16f / 9),
        onReset = null,
        onRelease = { it.player = null },
        update = { it.player = player },
    )
}
