package app.bba.replay.player

import android.content.Context
import android.graphics.Color
import android.os.SystemClock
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.C
import androidx.media3.common.Format
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Tracks
import androidx.media3.common.Timeline
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.HttpDataSource
import app.bba.replay.BuildConfig
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.DecoderReuseEvaluation
import androidx.media3.exoplayer.SeekParameters
import androidx.media3.exoplayer.analytics.AnalyticsListener
import androidx.media3.exoplayer.video.VideoFrameMetadataListener
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
import androidx.media3.ui.PlayerView
import app.bba.replay.R
import app.bba.replay.data.VideoTimeline
import app.bba.replay.data.mapTime
import app.bba.replay.ui.VideoHighlight
import kotlinx.coroutines.delay
import okhttp3.OkHttpClient
import java.util.Locale

internal enum class VideoTrack { SOURCE, ANALYSIS }

internal sealed interface TrackSelection {
    data class Linked(val targetMs: Long) : TrackSelection
    data object Independent : TrackSelection
    data object MissingMapping : TrackSelection
}

internal fun trackSelection(timeline: VideoTimeline?, from: VideoTrack, position: Long): TrackSelection {
    if (timeline?.status != "verified") return TrackSelection.Independent
    val mapped = timeline.mapTime(from == VideoTrack.SOURCE, position)
    val target = if (from == VideoTrack.SOURCE) mapped.analysisMs else mapped.sourceMs
    return if (mapped.mapped && target != null) TrackSelection.Linked(target) else TrackSelection.MissingMapping
}

internal data class ReplayBookmark(
    val track: VideoTrack = VideoTrack.SOURCE,
    val sourceMs: Long = 0,
    val analysisMs: Long = 0,
    val speed: Float = 1f,
    val muted: Boolean = false,
)

internal val replaySpeeds = listOf(.5f, .75f, 1f, 1.25f, 1.5f, 2f)
internal const val PLAYBACK_UI_INTERVAL_MS = 125L
internal const val EVIDENCE_STOP_INTERVAL_MS = 20L

internal fun boundedPlaybackPosition(current: Long, duration: Long): Long =
    current.coerceIn(0L, if (duration >= 0) duration else Long.MAX_VALUE)

internal const val OBSERVATION_CONFIRM_TIMEOUT_MS = 3000L
internal enum class ObservationStopAction { WAIT, CANCEL, SEEK_UNCONFIRMED, SEEK_AND_VERIFY, COMPLETE, TIMEOUT }

internal fun observationStopAction(
    current: Long, end: Long, duration: Long, ready: Boolean, ended: Boolean,
    settling: Boolean, playbackIntent: Boolean, confirmationElapsedMs: Long = 0L,
): ObservationStopAction {
    if (duration > 0 && end >= duration) return ObservationStopAction.CANCEL
    if (ended) return if (current >= end) ObservationStopAction.SEEK_UNCONFIRMED else ObservationStopAction.CANCEL
    val usable = duration > 0 && ready
    if (!settling && current >= end) {
        return if (usable) ObservationStopAction.SEEK_AND_VERIFY else ObservationStopAction.SEEK_UNCONFIRMED
    }
    if (settling && usable && current == end && !playbackIntent) return ObservationStopAction.COMPLETE
    if (settling && confirmationElapsedMs >= OBSERVATION_CONFIRM_TIMEOUT_MS) return ObservationStopAction.TIMEOUT
    return ObservationStopAction.WAIT
}

internal interface ReplayControls {
    val track: VideoTrack
    val sourceDuration: Long?
    val sourcePosition: Long
    val hasAnalysis: Boolean
    val position: Long
    val duration: Long
    val isPlaying: Boolean
    val hasPlaybackIntent: Boolean
    val failed: Boolean
    val speed: Float
    val audio: PlaybackAudio get() = PlaybackAudio.UNKNOWN
    val muted: Boolean get() = false
    val controlsLocked: Boolean get() = false
    val pendingTrackSwitch: VideoTrack? get() = null
    fun dismissTrackSwitch() = Unit
    fun canSelectTrack(target: VideoTrack): Boolean = !controlsLocked && (target == VideoTrack.SOURCE || hasAnalysis)
    fun currentSourcePosition(): Long = sourcePosition
    fun toggleMute() = Unit
    fun diagnosticsSnapshot(): PlaybackDiagnosticsSnapshot? = null
    fun selectTrack(target: VideoTrack)
    fun selectTrackIndependently(target: VideoTrack) = selectTrack(target)
    fun seekSource(target: Long)
    fun seekEvidence(target: Long, context: LocationContext) = seekSource(target)
    fun playSourceWindow(window: ReplayWindow)
    fun canSeekSource(target: Long): Boolean
    fun pause()
    fun beginManualSeek() = pause()
    fun seekPaused(target: Long)
    fun togglePlayback()
    fun changeSpeed(value: Float)
}

@OptIn(UnstableApi::class)
internal class ReplaySession(
    val player: ExoPlayer,
    sourceUrl: String,
    analysisUrl: String?,
    restored: ReplayBookmark,
    private val timeline: () -> VideoTimeline? = { null },
) : ReplayControls {
    private var media by mutableStateOf(MediaAddresses(sourceUrl, analysisUrl))
    private val blocked = mutableStateMapOf<String, MediaFailure>()
    private val refreshed = mutableStateMapOf<String, Boolean>()
    override var track by mutableStateOf(restored.track.takeIf { analysisUrl != null } ?: VideoTrack.SOURCE)
        private set
    override var sourceDuration by mutableStateOf<Long?>(null)
        private set
    private var sourceBookmark by mutableLongStateOf(restored.sourceMs)
    private var analysisBookmark = restored.analysisMs
    override val sourcePosition: Long get() = if (track == VideoTrack.SOURCE) position
        else timeline().mapTime(false, position).sourceMs ?: sourceBookmark
    override fun currentSourcePosition(): Long {
        val current = observedPosition()
        return if (track == VideoTrack.SOURCE) current else timeline().mapTime(false, current).sourceMs ?: sourceBookmark
    }
    override val hasAnalysis: Boolean get() = media.analysis != null
    override var position by mutableLongStateOf(0L)
        private set
    override var duration by mutableLongStateOf(C.TIME_UNSET)
        private set
    override var isPlaying by mutableStateOf(false)
        private set
    override var hasPlaybackIntent by mutableStateOf(false)
        private set
    var buffering by mutableStateOf(true)
        private set
    var videoRendered by mutableStateOf(false)
        private set
    var failure by mutableStateOf<MediaFailure?>(null)
        private set
    override val failed: Boolean get() = failure != null
    override var controlsLocked by mutableStateOf(false)
        private set
    override var pendingTrackSwitch by mutableStateOf<VideoTrack?>(null)
        private set
    override fun dismissTrackSwitch() { pendingTrackSwitch = null }
    val currentAddress: String get() = requireNotNull(media.address(track))
    val recoveryExhausted: Boolean get() = refreshed[currentAddress] == true
    override var speed by mutableFloatStateOf(restored.speed)
        private set
    override var audio by mutableStateOf(PlaybackAudio.UNKNOWN)
        private set
    override var muted by mutableStateOf(restored.muted)
        private set
    var stopAt by mutableStateOf<Long?>(null)
        private set
    private var observationComplete: (() -> Unit)? = null
    private var observationConfirmStarted: Long? = null
    var observationNotice by mutableStateOf<String?>(null)
        private set
    private var beforePractice: ReplayBookmark? = null
    private var lastExactSeek: Long? = null
    private var initialStartCheck: Long? = null
    private val diagnostics = if (BuildConfig.DEBUG) PlaybackDiagnostics(SystemClock::elapsedRealtime) else null
    private var stopLocation: LocationContext? = null
    private var capturePeriodUid: Any? = null
    private var frameListenerAttached = false
    private val frameListener = diagnostics?.let { stats ->
        VideoFrameMetadataListener { presentationTimeUs, _, _, _ -> stats.locations.frame(presentationTimeUs) }
    }

    private val analytics = diagnostics?.let { stats ->
        object : AnalyticsListener {
            override fun onDroppedVideoFrames(eventTime: AnalyticsListener.EventTime, droppedFrames: Int, elapsedMs: Long) {
                stats.dropped(droppedFrames)
            }
            override fun onVideoInputFormatChanged(eventTime: AnalyticsListener.EventTime, format: Format,
                decoderReuseEvaluation: DecoderReuseEvaluation?) {
                stats.videoFormat(format.sampleMimeType, format.width, format.height)
            }
        }
    }

    val listener = object : Player.Listener {
        override fun onEvents(player: Player, events: Player.Events) {
            val start = initialStartCheck
            val total = player.duration
            if (start != null && total >= 0 && player.playbackState != Player.STATE_IDLE) {
                initialStartCheck = null
                val bounded = boundedPlaybackPosition(start, total)
                if (bounded != start && player.currentPosition != bounded) {
                    val token = diagnostics?.locations?.retarget(track, bounded)
                    player.seekTo(bounded)
                    locationFence(token)
                }
            }
            sync()
        }
        override fun onRenderedFirstFrame() {
            videoRendered = true
            diagnostics?.firstFrame()
        }
        override fun onPlaybackStateChanged(playbackState: Int) { diagnostics?.state(playbackState) }
        override fun onTracksChanged(tracks: Tracks) {
            audio = playbackAudio(tracks)
            if (diagnostics != null) {
                val format = tracks.groups.firstNotNullOfOrNull { group ->
                    if (group.type == C.TRACK_TYPE_VIDEO) (0 until group.length).firstOrNull(group::isTrackSelected)
                        ?.let(group::getTrackFormat) else null
                }
                format?.let { diagnostics.videoFormat(it.sampleMimeType, it.width, it.height) }
            }
        }
        override fun onPlayerError(error: PlaybackException) {
            dismissTrackSwitch()
            clearStop()
            val known = boundedPlaybackPosition(player.currentPosition, player.duration)
            if (player.duration >= 0 || known > 0) position = known
            val reason = mediaFailure(httpStatus(error))
            failure = reason
            if (reason != MediaFailure.TEMPORARY) blocked[currentAddress] = reason
            player.pause()
            isPlaying = false
            hasPlaybackIntent = false
            buffering = false
            diagnostics?.interrupted()
            clearFrameListener()
        }
    }

    fun attachDiagnostics() { analytics?.let(player::addAnalyticsListener) }
    fun detachDiagnostics() {
        endLocationSampling()
        analytics?.let(player::removeAnalyticsListener)
    }
    override fun diagnosticsSnapshot(): PlaybackDiagnosticsSnapshot? {
        observeLocation()
        return diagnostics?.snapshot(audio)
    }

    private fun clearFrameListener() {
        if (frameListenerAttached) {
            frameListener?.let(player::clearVideoFrameMetadataListener)
            frameListenerAttached = false
        }
        capturePeriodUid = null
    }

    fun endLocationSampling() {
        diagnostics?.locations?.interrupt()
        clearFrameListener()
    }

    // Renderer PTS is period-relative. Confirm a single, non-live, zero-offset period;
    // reject timeline/period changes rather than guessing an offset to window position.
    private fun currentWindow(): Timeline.Window? {
        val timeline = player.currentTimeline
        if (player.currentMediaItemIndex !in 0 until timeline.windowCount) return null
        return timeline.getWindow(player.currentMediaItemIndex, Timeline.Window()).takeUnless { it.isPlaceholder }
    }

    private fun alignedPeriodUid(): Any? {
        val timeline = player.currentTimeline
        val window = currentWindow() ?: return null
        val address = media.address(track)
        if (timeline.windowCount != 1 || timeline.periodCount != 1 || player.isPlayingAd ||
            window.isDynamic || window.isLive || window.positionInFirstPeriodUs != 0L ||
            address == null || window.mediaItem.localConfiguration?.uri?.toString() != address ||
            player.currentMediaItem?.localConfiguration?.uri?.toString() != address) return null
        val period = timeline.getPeriod(0, Timeline.Period(), true)
        return period.uid?.takeIf { period.positionInWindowUs == 0L }
    }

    private fun beginLocation(context: LocationContext, target: Long, sent: Long, sameTrack: Boolean,
        overlapped: Boolean = false): LocationToken? {
        val stats = diagnostics ?: return null
        val evidence = context.operation in setOf(LocationOperation.PREVIOUS_SHOT, LocationOperation.NEXT_SHOT,
            LocationOperation.RALLY_SHOT, LocationOperation.EVIDENCE_SHOT, LocationOperation.GROUP_END, LocationOperation.THREE_SHOT_END)
        val period = if (sameTrack && evidence && !overlapped && track == VideoTrack.SOURCE &&
            player.playbackState == Player.STATE_READY && player.currentPosition != sent)
            alignedPeriodUid() else null
        val token = stats.locations.start(track, context, target, sent, period != null,
            when {
                !sameTrack -> CandidateStatus.MEDIA_CHANGED
                evidence && overlapped -> CandidateStatus.AMBIGUOUS
                evidence && player.currentPosition == sent -> CandidateStatus.NOT_OBSERVED
                evidence && period == null -> CandidateStatus.TIME_BASE_UNKNOWN
                else -> CandidateStatus.NOT_REQUESTED
            })
        capturePeriodUid = period
        if (period != null && !frameListenerAttached) {
            frameListener?.let(player::setVideoFrameMetadataListener)
            frameListenerAttached = true
        }
        return token
    }

    private fun locationFence(token: LocationToken?) {
        val stats = diagnostics ?: return
        if (token == null) return
        // An immediate PlayerMessage is queued behind the seek/prepare command on the
        // playback looper. Frames delivered before it cannot belong to this sample.
        player.createMessage { _, _ -> stats.locations.playbackFence(token) }
            .setLooper(player.playbackLooper).send()
    }

    private fun observeLocation() {
        val locations = diagnostics?.locations ?: return
        if (locations.hasPending) {
            val window = currentWindow()
            val address = media.address(track)
            val matches = address != null && window?.mediaItem?.localConfiguration?.uri?.toString() == address &&
                player.currentMediaItem?.localConfiguration?.uri?.toString() == address
            val pausedReady = !failed && player.playbackState == Player.STATE_READY &&
                !player.playWhenReady && !player.isPlaying && player.duration >= 0 && !player.isPlayingAd
            locations.observe(track, pausedReady, player.currentPosition.takeIf { it >= 0 }, matches,
                capturePeriodUid?.let { it == alignedPeriodUid() } == true)
        }
        if (!locations.capturingFrame) clearFrameListener()
    }

    override fun toggleMute() {
        if (audio != PlaybackAudio.AVAILABLE || controlsLocked) return
        muted = !muted
        player.volume = if (muted) 0f else 1f
    }

    fun sync(observeDiagnostics: Boolean = true) {
        if (failed) return
        duration = player.duration
        position = observedPosition()
        if (track == VideoTrack.SOURCE && duration > 0) sourceDuration = duration
        buffering = player.playbackState == Player.STATE_BUFFERING
        isPlaying = player.isPlaying
        hasPlaybackIntent = player.playWhenReady && player.playbackState != Player.STATE_ENDED
        if (observeDiagnostics) observeLocation()
    }

    fun checkEvidenceStop() {
        val end = stopAt ?: return
        val total = player.duration
        val complete = observationComplete
        if (complete != null) {
            val current = boundedPlaybackPosition(player.currentPosition, total)
            when (observationStopAction(current, end, total,
                ready = player.playbackState == Player.STATE_READY && videoRendered,
                ended = player.playbackState == Player.STATE_ENDED,
                settling = observationConfirmStarted != null, playbackIntent = player.playWhenReady,
                confirmationElapsedMs = observationConfirmStarted?.let { SystemClock.elapsedRealtime() - it } ?: 0L)) {
                ObservationStopAction.CANCEL -> pause()
                ObservationStopAction.SEEK_UNCONFIRMED -> {
                    seekPausedInternal(end, null)
                    observationNotice = "本次停点未确认，请重看前两拍"
                }
                ObservationStopAction.SEEK_AND_VERIFY -> {
                    seekPausedInternal(end, null)
                    if (!failed) {
                        stopAt = end
                        observationComplete = complete
                        observationConfirmStarted = SystemClock.elapsedRealtime()
                    }
                }
                ObservationStopAction.COMPLETE -> {
                    clearStop()
                    complete()
                }
                ObservationStopAction.TIMEOUT -> {
                    pause()
                    observationNotice = "本次停点未确认，请重看前两拍"
                }
                ObservationStopAction.WAIT -> Unit
            }
            return
        }
        val location = stopLocation
        if (total > 0 && end >= total) {
            location?.let { diagnostics?.locations?.unissued(track, it, end, LocationStatus.UNAVAILABLE) }
            pause()
        }
        else if (boundedPlaybackPosition(player.currentPosition, total) >= end ||
            player.playbackState == Player.STATE_ENDED) seekPausedInternal(end, location)
    }

    private fun clearStop() {
        stopAt = null
        observationComplete = null
        observationConfirmStarted = null
        observationNotice = null
        stopLocation = null
    }

    override fun pause() {
        clearStop()
        player.pause()
        sync()
    }

    override fun beginManualSeek() {
        endLocationSampling()
        pause()
    }

    override fun seekPaused(target: Long) = seekPausedInternal(target,
        if (diagnostics != null && beforePractice == null) LocationContext(LocationOperation.MANUAL) else null)

    private fun seekPausedInternal(target: Long, context: LocationContext?) {
        if (failed || controlsLocked) return
        val overlapped = diagnostics?.locations?.hasPending == true
        endLocationSampling()
        initialStartCheck = null
        val bounded = boundedPlaybackPosition(target, player.duration)
        pause()
        if (lastExactSeek != bounded || player.currentPosition != bounded) {
            lastExactSeek = bounded
            diagnostics?.seekRequested()
            val token = context?.let { beginLocation(it, target, bounded, sameTrack = true, overlapped = overlapped) }
            player.seekTo(bounded)
            locationFence(token)
        } else if (context != null) {
            diagnostics?.locations?.unissued(track, context, target, LocationStatus.DEDUPLICATED)
        }
        sync(observeDiagnostics = false)
    }

    fun prepareInitial() {
        selectMedia(track, if (track == VideoTrack.SOURCE) sourceBookmark else analysisBookmark)
        player.setPlaybackSpeed(speed)
        player.volume = if (muted) 0f else 1f
    }

    override fun selectTrack(target: VideoTrack) {
        if (track == target) { dismissTrackSwitch(); return }
        if (!canSelectTrack(target)) return
        val at = observedPosition()
        when (val selection = trackSelection(timeline(), track, at)) {
            TrackSelection.Independent -> selectTrackIndependently(target)
            TrackSelection.MissingMapping -> {
                endLocationSampling()
                if (diagnostics != null && beforePractice == null) diagnostics.locations.unissued(target, LocationContext(LocationOperation.MAPPING_GAP),
                    null, LocationStatus.UNMAPPED)
                pendingTrackSwitch = target
            }
            is TrackSelection.Linked -> {
                saveCurrentTrack(at)
                selectMedia(target, selection.targetMs,
                    if (diagnostics != null && beforePractice == null) LocationContext(LocationOperation.LINKED_TRACK) else null)
            }
        }
    }

    override fun selectTrackIndependently(target: VideoTrack) {
        if (track == target || !canSelectTrack(target)) return
        dismissTrackSwitch()
        saveCurrentTrack()
        selectMedia(target, if (target == VideoTrack.SOURCE) sourceBookmark else analysisBookmark,
            if (diagnostics != null && beforePractice == null) LocationContext(LocationOperation.INDEPENDENT_TRACK) else null)
    }

    override fun seekSource(target: Long) = seekSourceInternal(target, null)

    override fun seekEvidence(target: Long, context: LocationContext) =
        seekSourceInternal(target, context.takeIf { diagnostics != null && beforePractice == null })

    private fun seekSourceInternal(target: Long, context: LocationContext?) {
        if (!canSeekSource(target)) return
        dismissTrackSwitch()
        if (track == VideoTrack.SOURCE) seekPausedInternal(target, context) else {
            saveCurrentTrack()
            selectMedia(VideoTrack.SOURCE, target, context)
        }
    }

    override fun playSourceWindow(window: ReplayWindow) {
        if (!canSeekSource(window.endMs)) return
        if (window.shots.size == 1) {
            seekReportedShot(window.endMs) { window.locationContext(0, LocationOperation.EVIDENCE_SHOT) }
            return
        }
        seekSource(window.preRollMs)
        stopAt = window.endMs
        if (diagnostics != null && beforePractice == null) stopLocation = window.locationContext(window.shots.lastIndex,
            if (window.shots.size == 3) LocationOperation.THREE_SHOT_END else LocationOperation.GROUP_END)
        lastExactSeek = null
        player.play()
        sync()
    }

    fun beginPractice() {
        endLocationSampling()
        dismissTrackSwitch()
        pause()
        if (beforePractice == null) beforePractice = bookmark()
    }

    fun endPractice() {
        val saved = beforePractice ?: return
        beforePractice = null
        endLocationSampling()
        pause()
        updateMedia(media, saved, retainPosition = true)
        if (failure == MediaFailure.TEMPORARY && track == saved.track) {
            // Retain the original retry target even though the current decoder cannot seek yet.
            position = boundedPlaybackPosition(if (track == VideoTrack.SOURCE) saved.sourceMs else saved.analysisMs,
                player.duration)
            lastExactSeek = null
        }
    }

    fun playObservation(window: ReplayWindow, complete: () -> Unit) {
        if (window.shots.size != 2 || !canSeekSource(window.endMs)) return
        playSourceWindow(window)
        observationComplete = complete
    }

    override fun canSeekSource(target: Long): Boolean =
        !controlsLocked && media.source !in blocked && target >= 0 && (sourceDuration?.let { target < it } ?: true) &&
            (track != VideoTrack.SOURCE || !failed)

    override fun canSelectTrack(target: VideoTrack): Boolean = !controlsLocked &&
        media.address(target)?.let { it !in blocked } == true

    fun lockControls(value: Boolean) {
        if (value) { endLocationSampling(); dismissTrackSwitch(); pause() }
        controlsLocked = value
    }

    fun bookmark(): ReplayBookmark {
        beforePractice?.let { return it }
        saveCurrentTrack()
        return ReplayBookmark(track, sourceBookmark, analysisBookmark, speed, muted)
    }

    private fun observedPosition(): Long = if (failed) position else
        initialStartCheck?.takeIf { player.duration < 0 } ?: boundedPlaybackPosition(player.currentPosition, player.duration)

    private fun saveCurrentTrack(current: Long = observedPosition()) {
        if (track == VideoTrack.SOURCE) sourceBookmark = current else analysisBookmark = current
    }

    private fun selectMedia(target: VideoTrack, start: Long, context: LocationContext? = null) {
        dismissTrackSwitch()
        val url = requireNotNull(media.address(target))
        endLocationSampling()
        pause()
        initialStartCheck = null
        track = target
        position = start
        duration = C.TIME_UNSET
        audio = PlaybackAudio.UNKNOWN
        lastExactSeek = null
        videoRendered = false
        failure = null
        buffering = true
        diagnostics?.beginTrack()
        val token = context?.let { beginLocation(it, start, start, sameTrack = false) }
        player.setMediaItem(MediaItem.fromUri(url), start)
        initialStartCheck = start
        player.prepare()
        locationFence(token)
        diagnostics?.state(player.playbackState)
    }

    override fun togglePlayback() {
        if (controlsLocked || failed) return
        if (hasPlaybackIntent) {
            pause()
        } else {
            endLocationSampling()
            if (player.playbackState == Player.STATE_ENDED) {
                diagnostics?.seekRequested()
                player.seekTo(0)
            }
            lastExactSeek = null
            player.play()
            sync()
        }
    }

    override fun changeSpeed(value: Float) {
        if (controlsLocked) return
        speed = value
        player.setPlaybackSpeed(speed)
    }

    fun retry() {
        if (failure != MediaFailure.TEMPORARY || controlsLocked) return
        val at = position
        endLocationSampling()
        failure = null
        pause()
        if (player.currentPosition != at) player.seekTo(boundedPlaybackPosition(at, player.duration))
        diagnostics?.beginTrack()
        player.prepare()
        diagnostics?.state(player.playbackState)
    }

    fun updateMedia(next: MediaAddresses, saved: ReplayBookmark, retainPosition: Boolean,
        refreshedAddress: String? = null, pauseAfterUpdate: Boolean = true) {
        dismissTrackSwitch()
        endLocationSampling()
        beforePractice = null
        if (refreshedAddress != null) refreshed[refreshedAddress] = true
        val previous = media
        val previousAddress = currentAddress
        val plan = planMediaUpdate(previous, next, track, saved, retainPosition, blocked.keys)
        val bookmark = plan.bookmark
        if (pauseAfterUpdate || plan.prepare || plan.unavailable) pause()
        if (previous.source != next.source) sourceDuration = null
        media = next
        sourceBookmark = bookmark.sourceMs
        analysisBookmark = bookmark.analysisMs
        speed = bookmark.speed
        muted = bookmark.muted
        val at = if (bookmark.track == VideoTrack.SOURCE) bookmark.sourceMs else bookmark.analysisMs
        if (plan.unavailable) {
            val changed = previousAddress != plan.address || track != bookmark.track
            track = bookmark.track
            failure = blocked.getValue(plan.address)
            initialStartCheck = null
            if (changed) {
                player.stop()
                player.clearMediaItems()
                duration = C.TIME_UNSET
            }
            position = at
            buffering = false
        } else if (plan.prepare) {
            selectMedia(bookmark.track, at)
            player.setPlaybackSpeed(speed)
            player.volume = if (muted) 0f else 1f
        } else if (!failed && pauseAfterUpdate) {
            val bounded = boundedPlaybackPosition(at, player.duration)
            if (player.currentPosition != bounded) {
                diagnostics?.seekRequested()
                player.seekTo(bounded)
                sync()
            }
        }
    }
}

@OptIn(UnstableApi::class)
@Composable
internal fun rememberReplaySession(
    sourceUrl: String,
    analysisUrl: String?,
    client: OkHttpClient,
    restored: ReplayBookmark,
    localDemo: Boolean = false,
    timeline: VideoTimeline? = null,
    sessionKey: String = sourceUrl,
    onSave: (ReplayBookmark) -> Unit,
): ReplaySession {
    val context = LocalContext.current.applicationContext
    val owner = LocalLifecycleOwner.current
    val save by rememberUpdatedState(onSave)
    val currentTimeline by rememberUpdatedState(timeline)
    require(!localDemo || (BuildConfig.DEBUG && sourceUrl == "asset:///report-demo/demo.mp4" && analysisUrl == null))
    val session = remember(context, sessionKey, client, localDemo) {
        ReplaySession(createPlayer(context, client, localDemo), sourceUrl, analysisUrl, restored) { currentTimeline }
    }

    DisposableEffect(session, owner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) {
                session.endLocationSampling()
                session.pause()
                save(session.bookmark())
            }
        }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer) }
    }

    DisposableEffect(session) {
        val player = session.player
        player.addListener(session.listener)
        session.attachDiagnostics()
        session.prepareInitial()
        onDispose {
            save(session.bookmark())
            player.removeListener(session.listener)
            session.detachDiagnostics()
            player.release()
        }
    }

    var savedTrack by remember(session) { mutableStateOf(session.track) }
    LaunchedEffect(session, session.track) {
        if (savedTrack != session.track) {
            savedTrack = session.track
            save(session.bookmark())
        }
    }

    LaunchedEffect(session) {
        while (true) {
            session.sync()
            delay(if (session.isPlaying) PLAYBACK_UI_INTERVAL_MS else 250L)
        }
    }
    val stopAt = session.stopAt
    LaunchedEffect(session, stopAt) {
        if (stopAt != null) while (session.stopAt == stopAt) {
            session.checkEvidenceStop()
            delay(EVIDENCE_STOP_INTERVAL_MS)
        }
    }
    return session
}

@OptIn(UnstableApi::class)
private fun createPlayer(context: Context, client: OkHttpClient, localDemo: Boolean): ExoPlayer {
    val network = OkHttpDataSource.Factory(client)
    val source = if (localDemo) DefaultDataSource.Factory(context, network) else network
    return ExoPlayer.Builder(context)
        .setMediaSourceFactory(DefaultMediaSourceFactory(source).setLoadErrorHandlingPolicy(object : DefaultLoadErrorHandlingPolicy() {
            override fun getRetryDelayMsFor(loadErrorInfo: LoadErrorHandlingPolicy.LoadErrorInfo): Long =
                if (mediaFailure(httpStatus(loadErrorInfo.exception)) != MediaFailure.TEMPORARY) C.TIME_UNSET
                else super.getRetryDelayMsFor(loadErrorInfo)
        }))
        .setAudioAttributes(movieAudioAttributes(), true)
        .build()
        .apply { setSeekParameters(SeekParameters.EXACT) }
}

private fun httpStatus(error: Throwable): Int? = generateSequence(error) { it.cause }
    .filterIsInstance<HttpDataSource.InvalidResponseCodeException>().firstOrNull()?.responseCode

@OptIn(UnstableApi::class)
@Composable
internal fun ReplayVideoSurface(session: ReplaySession, refreshing: Boolean = false,
    refreshReport: (() -> Unit)? = null, back: () -> Unit = {}, refreshError: String? = null) {
    AndroidView(
        factory = { context ->
            (LayoutInflater.from(context).inflate(R.layout.replay_surface, null) as PlayerView).apply {
                useController = false
                setEnableComposeSurfaceSyncWorkaround(true)
                setShutterBackgroundColor(Color.BLACK)
                player = session.player
            }
        },
        modifier = Modifier.fillMaxSize().testTag(if (session.videoRendered) "video-rendered" else "video"),
        onReset = null,
        onRelease = { it.player = null },
        update = { if (it.player !== session.player) it.player = session.player },
    )
    when {
        session.failed -> Column(Modifier.padding(12.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            val message = when (session.failure) {
                MediaFailure.AUTHENTICATION -> "登录已失效，请重新登录。"
                MediaFailure.FORBIDDEN -> "当前账号无权访问此视频。"
                MediaFailure.EXPIRED -> if (session.recoveryExhausted) "视频暂不可用，可继续查看报告。" else "视频地址已失效。"
                else -> "视频暂时无法播放。"
            }
            Text(message, color = ComposeColor.White, style = MaterialTheme.typography.bodySmall)
            if (session.failure == MediaFailure.EXPIRED && refreshError != null)
                Text(refreshError, color = ComposeColor.White, style = MaterialTheme.typography.labelSmall)
            if (session.failure == MediaFailure.EXPIRED && !session.recoveryExhausted && refreshReport != null)
                Button(refreshReport, enabled = !refreshing && !session.controlsLocked) { Text(if (refreshing) "正在刷新报告" else "刷新报告并续看") }
            if (session.failure == MediaFailure.TEMPORARY) Button(session::retry, enabled = !session.controlsLocked) { Text("重试播放") }
            TextButton(back) { Text("返回比赛", color = VideoHighlight) }
        }
        session.buffering || !session.videoRendered -> CircularProgressIndicator(Modifier.size(30.dp), color = VideoHighlight)
    }
}

@Composable
internal fun ReplayPlayer(
    session: ReplayControls,
    fullscreen: Boolean,
    previous: (() -> Unit)? = null,
    next: (() -> Unit)? = null,
    surface: @Composable () -> Unit,
    fitAvailableHeight: Boolean = fullscreen,
    onCollapse: (() -> Unit)? = null,
    onFullscreen: () -> Unit,
) {
    var showSpeeds by remember { mutableStateOf(false) }
    val duration = session.duration
    Column(Modifier.fillMaxWidth().then(if (fitAvailableHeight) Modifier.fillMaxHeight() else Modifier)
        .background(MaterialTheme.colorScheme.surface)) {
        Box(
            if (fitAvailableHeight) Modifier.weight(1f).fillMaxWidth().background(ComposeColor.Black)
            else Modifier.fillMaxWidth().aspectRatio(16f / 9).background(ComposeColor.Black),
            contentAlignment = Alignment.Center,
        ) {
            surface()
        }
        ReplayProgress(session, duration, onCollapse)
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically) {
            TextButton(session::togglePlayback, enabled = !session.failed && !session.controlsLocked && duration > 0) {
                Text(if (session.hasPlaybackIntent) "暂停" else "播放")
            }
            TextButton(onClick = { previous?.invoke() }, enabled = previous != null,
                contentPadding = PaddingValues(horizontal = 5.dp)) { Text("上一拍") }
            TextButton(onClick = { next?.invoke() }, enabled = next != null,
                contentPadding = PaddingValues(horizontal = 5.dp)) { Text("下一拍") }
            Spacer(Modifier.weight(1f))
            Box {
                TextButton({ showSpeeds = true }, contentPadding = PaddingValues(horizontal = 6.dp)) {
                    Text("${session.speed}×")
                }
                DropdownMenu(showSpeeds, { showSpeeds = false }) {
                    replaySpeeds.forEach { value ->
                        DropdownMenuItem(
                            text = { Text("${value}×" + if (value == session.speed) " · 当前" else "") },
                            onClick = { session.changeSpeed(value); showSpeeds = false },
                        )
                    }
                }
            }
            TextButton(onFullscreen, contentPadding = PaddingValues(horizontal = 5.dp)) {
                Text(if (fullscreen) "退出全屏" else "全屏")
            }
        }
    }
}

@Composable
private fun ReplayProgress(session: ReplayControls, duration: Long, onCollapse: (() -> Unit)?) {
    var drag by remember(session, session.track) { mutableStateOf<Float?>(null) }
    if (duration > 0 || onCollapse != null) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            if (duration > 0) {
                Slider(
                    value = drag ?: session.position.toFloat().coerceIn(0f, duration.toFloat()),
                    valueRange = 0f..duration.toFloat(),
                    onValueChange = {
                        if (drag == null) session.beginManualSeek()
                        drag = it
                    },
                    onValueChangeFinished = {
                        drag?.let { session.seekPaused(it.toLong()) }
                        drag = null
                    },
                    modifier = Modifier.weight(1f).padding(horizontal = 6.dp).testTag("video-slider"),
                    enabled = !session.failed && !session.controlsLocked,
                )
            } else Spacer(Modifier.weight(1f))
            if (onCollapse != null) TextButton(onCollapse, contentPadding = PaddingValues(horizontal = 8.dp)) {
                Text("收起视频")
            }
        }
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(clockText(drag?.toLong() ?: session.position),
            modifier = Modifier.testTag("video-position"),
            style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace)
        Text(if (duration > 0) "/ ${clockText(duration)}" else "/ —",
            style = MaterialTheme.typography.labelMedium, fontFamily = FontFamily.Monospace)
        Spacer(Modifier.weight(1f))
        PlaybackAudioControl(session.audio, session.muted, session::toggleMute)
    }
}

@Composable
internal fun PlaybackAudioControl(audio: PlaybackAudio, muted: Boolean, toggle: () -> Unit) {
    when (audio) {
        PlaybackAudio.AVAILABLE -> TextButton(toggle, contentPadding = PaddingValues(horizontal = 4.dp)) {
            Text(if (muted) "恢复声音" else "静音", style = MaterialTheme.typography.labelMedium)
        }
        PlaybackAudio.ABSENT -> Text("当前视频无音轨", style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        PlaybackAudio.UNAVAILABLE -> Text("音轨暂不可用", style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        PlaybackAudio.UNKNOWN -> Unit
    }
}

@Composable
internal fun CompactReplayPlayer(session: ReplayControls, expand: () -> Unit) {
    Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.medium) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically) {
            TextButton(session::togglePlayback, enabled = !session.failed && !session.controlsLocked && session.duration > 0) {
                Text(if (session.hasPlaybackIntent) "暂停" else "播放")
            }
            Column(Modifier.weight(1f).padding(horizontal = 2.dp)) {
                Text(clockText(session.position), Modifier.testTag("video-position"),
                    style = MaterialTheme.typography.labelLarge, fontFamily = FontFamily.Monospace)
                Text(if (session.track == VideoTrack.SOURCE) "原片 · ${session.speed}×" else "成片 · ${session.speed}×",
                    color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.labelSmall,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            TextButton(expand) { Text("展开视频") }
        }
    }
}

internal fun clockText(ms: Long): String =
    String.format(Locale.ROOT, "%d:%02d.%03d", ms / 60_000, ms / 1000 % 60, ms % 1000)
