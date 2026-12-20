package app.bba.replay.player

internal enum class MediaFailure { AUTHENTICATION, FORBIDDEN, EXPIRED, TEMPORARY }

internal fun mediaFailure(status: Int?): MediaFailure = when (status) {
    401 -> MediaFailure.AUTHENTICATION
    403 -> MediaFailure.FORBIDDEN
    404, 410 -> MediaFailure.EXPIRED
    else -> MediaFailure.TEMPORARY
}

internal data class MediaAddresses(val source: String, val analysis: String?) {
    fun address(track: VideoTrack): String? = if (track == VideoTrack.SOURCE) source else analysis
}

internal data class MediaUpdatePlan(val bookmark: ReplayBookmark, val address: String, val prepare: Boolean, val unavailable: Boolean)

internal fun planMediaUpdate(
    previous: MediaAddresses, next: MediaAddresses, currentTrack: VideoTrack, saved: ReplayBookmark,
    retainPosition: Boolean, blocked: Set<String>,
): MediaUpdatePlan {
    val bookmark = if (retainPosition) saved.copy(
        track = saved.track.takeIf { next.address(it) != null } ?: VideoTrack.SOURCE,
        sourceMs = saved.sourceMs.coerceAtLeast(0), analysisMs = saved.analysisMs.coerceAtLeast(0),
    ) else ReplayBookmark(speed = saved.speed, muted = saved.muted)
    val address = requireNotNull(next.address(bookmark.track))
    val unavailable = address in blocked
    return MediaUpdatePlan(bookmark, address,
        !unavailable && (!retainPosition || currentTrack != bookmark.track || previous.address(currentTrack) != address),
        unavailable)
}
