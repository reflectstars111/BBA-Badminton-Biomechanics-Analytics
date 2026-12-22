package app.bba.replay.ui

import android.app.Activity
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import app.bba.replay.BuildConfig
import app.bba.replay.data.*
import app.bba.replay.player.*
import okhttp3.OkHttpClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.flow.drop

@Composable
internal fun ReportScreen(
    id: String, repository: ReportRepository, mode: RunMode, activity: Activity,
    restored: ReportResume? = null,
    onResumeSaved: (ReportResume, Long) -> Unit,
    onResumeUnavailable: suspend () -> Unit,
    personalHistory: WorkflowRepository? = null,
    openRelatedReport: (String) -> Unit = {},
    back: () -> Unit,
) {
    val model: ReportViewModel = viewModel(key = id) { ReportViewModel(id, repository, mode) }
    val state by model.state.collectAsStateWithLifecycle()
    var fullscreen by rememberSaveable { mutableStateOf(false) }
    val report = state.report
    LaunchedEffect(state.unavailable) {
        if (state.unavailable) try { onResumeUnavailable() }
        catch (cancelled: CancellationException) { throw cancelled }
        catch (_: java.io.IOException) { /* The report error is already visible. */ }
    }

    BackHandler(fullscreen) { fullscreen = false }
    DisposableEffect(activity, fullscreen) {
        val previous = activity.requestedOrientation
        if (fullscreen) activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose { if (fullscreen) activity.requestedOrientation = previous }
    }
    if (report == null) {
        ReportPage(state, repository.mediaClient, null, mode, 0, {}, false, {}, back,
            model::ask, model::retry, model::changeSide, model::refresh) {}
        return
    }
    val valid = remember(id) { restored?.forReport(report) }
    var tab by rememberSaveable(id) { mutableIntStateOf(valid?.tab ?: 0) }
    var side by rememberSaveable(id) { mutableStateOf(valid?.side) }
    var sourceMs by rememberSaveable(id) { mutableLongStateOf(valid?.sourceMs ?: 0) }
    var analysisMs by rememberSaveable(id) { mutableLongStateOf(valid?.analysisMs ?: 0) }
    var analysisSelected by rememberSaveable(id) { mutableStateOf(valid?.track == VideoTrack.ANALYSIS) }
    var speed by rememberSaveable(id) { mutableFloatStateOf(1f) }
    var muted by rememberSaveable(id) { mutableStateOf(false) }
    var savedRevision by rememberSaveable(id) { mutableIntStateOf(report.revision) }
    var savedScope by rememberSaveable(id) { mutableStateOf(report.scope) }
    val rallyState = if (mode.isReal) rememberSaveable(id, stateSaver = listSaver<RallyReviewContext, Any>(
        save = { listOf(it.panel, it.rallyId.orEmpty(), it.side.orEmpty(), it.turnSide.orEmpty(), it.opener.orEmpty(), it.outcome?.name.orEmpty()) },
        restore = { RallyReviewContext(it[0] as Int, (it[1] as String).ifBlank { null }, (it[2] as String).ifBlank { null },
            (it[3] as String).ifBlank { null }, (it[4] as String).ifBlank { null },
            TurnOutcome.entries.firstOrNull { outcome -> outcome.name == it[5] }) },
    )) { mutableStateOf(valid?.rally ?: RallyReviewContext()) }
    else remember(id) { mutableStateOf(valid?.rally ?: RallyReviewContext()) }
    var rallyContext by rallyState
    var appliedReport by remember(id, repository) { mutableStateOf(report) }
    var appliedSequence by remember(id, repository) { mutableStateOf(state.update?.sequence) }
    var notice by remember(id) { mutableStateOf(when {
            restored == null -> null
            valid == null -> "报告已更新，将从当前版本开始复盘。"
            restored.track != valid.track -> "原分析成片不可用，已恢复原片位置。"
            else -> "已恢复上次复盘位置，点击播放继续。"
        }) }
    val initialBookmark = remember(id, repository) {
        if (savedRevision == report.revision && savedScope == report.scope)
            ReplayBookmark(if (analysisSelected) VideoTrack.ANALYSIS else VideoTrack.SOURCE, sourceMs, analysisMs, speed, muted)
        else state.update?.takeIf { savedScope == report.scope && it.kind in setOf(ReportUpdateKind.REVIEW, ReportUpdateKind.REVIEW_CHECK) }
            ?.bookmark ?: ReplayBookmark()
    }
    fun saveBookmark(bookmark: ReplayBookmark, debounceMs: Long = 0) {
        sourceMs = bookmark.sourceMs
        analysisMs = bookmark.analysisMs
        analysisSelected = bookmark.track == VideoTrack.ANALYSIS
        speed = bookmark.speed
        muted = bookmark.muted
        savedRevision = appliedReport.revision
        savedScope = appliedReport.scope
        if (!model.state.value.unavailable && (
                mode.isReal && !appliedReport.localDemo ||
                    BuildConfig.DEBUG && mode == RunMode.OFFLINE_DEMO && appliedReport.localDemo
                )) onResumeSaved(appliedReport.resumeSnapshot(bookmark, tab, side, rallyContext), debounceMs)
    }
    val session = rememberReplaySession(appliedReport.sourceUrl, appliedReport.analysisVideoUrl, repository.mediaClient,
        initialBookmark, localDemo = appliedReport.localDemo, timeline = appliedReport.videoTimeline,
        sessionKey = id, onSave = { saveBookmark(it) })
    val savePaused by rememberUpdatedState<() -> Unit>({ saveBookmark(session.bookmark()) })
    LaunchedEffect(session) {
        snapshotFlow { session.hasPlaybackIntent }.drop(1).collect { playing ->
            if (!playing) savePaused()
        }
    }
    fun leaveReport() {
        session.pause()
        saveBookmark(session.bookmark())
        back()
    }
    BackHandler(!fullscreen, onBack = ::leaveReport)
    LaunchedEffect(session, state.loading, state.reviewing, state.update?.sequence) {
        if (state.loading || state.reviewing) {
            session.lockControls(true)
            return@LaunchedEffect
        }
        val update = state.update
        if (update != null && update.sequence != appliedSequence) {
            val sameScope = appliedReport.id == report.id && appliedReport.scope == report.scope
            val sameVersion = sameScope && appliedReport.revision == report.revision
            val retain = sameVersion || (sameScope && update.kind in setOf(ReportUpdateKind.REVIEW, ReportUpdateKind.REVIEW_CHECK))
            val bookmark = update.bookmark ?: session.bookmark()
            if (!retain) {
                tab = 0; side = null; rallyContext = RallyReviewContext()
                notice = "报告已更新，将从当前版本开始复盘。"
            } else {
                side = side?.takeIf { it in report.availableSides() }
                rallyContext = rallyContext.forReport(report)
                notice = when {
                    bookmark.track == VideoTrack.ANALYSIS && report.analysisVideoUrl == null -> "分析成片不可用，已回到原片保存位置。"
                    update.kind == ReportUpdateKind.MEDIA -> "报告已刷新，视频保持暂停。"
                    !sameVersion && update.kind == ReportUpdateKind.REVIEW_CHECK -> "报告已更新，请核对最新复核内容。"
                    else -> null
                }
            }
            appliedReport = report
            session.updateMedia(MediaAddresses(report.sourceUrl, report.analysisVideoUrl), bookmark, retain,
                refreshedAddress = update.expiredAddress)
            appliedSequence = update.sequence
            saveBookmark(session.bookmark())
        } else if (savedRevision != report.revision || savedScope != report.scope) {
            if (savedScope != report.scope || update?.kind !in setOf(ReportUpdateKind.REVIEW, ReportUpdateKind.REVIEW_CHECK)) {
                tab = 0; side = null; rallyContext = RallyReviewContext()
                notice = "报告已更新，将从当前版本开始复盘。"
            }
            saveBookmark(session.bookmark())
        }
        session.lockControls(false)
    }
    val previewReview = BuildConfig.DEBUG && mode == RunMode.OFFLINE_DEMO && appliedReport.localDemo && appliedReport.scope == "dual_side"
    val reviewAvailable = previewReview || (mode.isReal && repository is ReportReviewRepository && !appliedReport.localDemo)
    fun refreshMedia() {
        session.pause()
        if (model.refreshMedia(session.bookmark(), session.currentAddress)) session.lockControls(true)
    }
    fun refreshReport() {
        if (model.state.value.reviewCheckRequired) {
            session.pause()
            if (model.checkReview(session.bookmark())) session.lockControls(true)
        } else if (mode.isReal && session.failure == MediaFailure.EXPIRED && !session.recoveryExhausted) refreshMedia()
        else model.refresh()
    }
    val contextReport = appliedReport
    val personalRepository = (repository as? RealReportRepository)?.personalTraining
        ?.takeIf { mode.isReal && appliedReport.scope == "dual_side" && !appliedReport.localDemo && personalHistory != null }
    var personalOpen by remember(appliedReport.id, appliedReport.revision, appliedReport.scope) { mutableStateOf(false) }
    val reportUi = rememberSaveableStateHolder()
    var identity by remember(repository, appliedReport.id, appliedReport.revision, appliedReport.scope) {
        mutableStateOf<ReportIdentity?>(null)
    }
    var identityChecked by remember(repository, appliedReport.id, appliedReport.revision, appliedReport.scope) { mutableStateOf(false) }
    LaunchedEffect(repository, appliedReport.id, appliedReport.revision, appliedReport.scope, tab, personalOpen) {
        val real = repository as? RealReportRepository
        if (!personalOpen && tab == 1 && mode.isReal && appliedReport.scope == "dual_side" && real != null && !identityChecked) {
            try {
                identity = real.annotatedPractice.identity(appliedReport.id).takeIf { it.matches(appliedReport) }
                identityChecked = true
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { identityChecked = true }
        }
    }
    fun contextCurrent() = contextReport.id == appliedReport.id && contextReport.revision == appliedReport.revision &&
        contextReport.scope == appliedReport.scope
    fun closePersonal() {
        personalOpen = false
        identity = null
        identityChecked = false
    }
    if (personalOpen && personalRepository != null && personalHistory != null) {
        BackHandler { closePersonal() }
        PersonalTrainingScreen(appliedReport, personalRepository, personalHistory, ::closePersonal,
            openPeerReport = { peer -> closePersonal(); saveBookmark(session.bookmark()); openRelatedReport(peer) })
        return
    }
    reportUi.SaveableStateProvider("report-ui") {
    ReportPage(state.copy(report = appliedReport), repository.mediaClient, session, mode, tab, {
        if (contextCurrent() && tab != it) {
            tab = it
            saveBookmark(session.bookmark(), debounceMs = 250)
        }
    },
        fullscreen, { fullscreen = !fullscreen }, ::leaveReport, model::ask, model::retry, model::changeSide, ::refreshReport,
        resumeNotice = notice, initialSide = side, onSideSelected = {
            if (contextCurrent() && side != it) {
                side = it
                saveBookmark(session.bookmark(), debounceMs = 250)
            }
        }, rallyContext = rallyContext,
        onRallyContext = { update ->
            if (contextCurrent()) {
                val next = update(rallyContext)
                if (rallyContext != next) {
                    rallyContext = next
                    saveBookmark(session.bookmark())
                }
            }
        }, reviewPreview = previewReview, identity = identity,
        openPersonalPractice = if (personalRepository != null && !state.loading && !state.reviewing) {
            {
                session.endLocationSampling()
                session.pause()
                saveBookmark(session.bookmark())
                personalOpen = true
            }
        } else null,
        reviewAction = if (reviewAvailable && state.reviewUnavailable == null && !state.reviewCheckRequired && !state.loading && !state.reviewing) {
            { op, rally, frame ->
                session.pause()
                model.openReview(op, rally, frame)
            }
        } else null) {
        ReplayVideoSurface(session, refreshing = state.loading,
            refreshReport = if (mode.isReal) ::refreshMedia else null, back = ::leaveReport, refreshError = state.error)
    }
    }
    state.review?.let { editor ->
        ReviewEditorDialog(state.report ?: appliedReport, editor, state.loading || state.reviewing, state.reviewUnavailable,
            model::editReview, model::confirmReview, model::closeReview,
            submit = { session.pause(); model.submitReview(session.bookmark()); if (model.state.value.reviewing) session.lockControls(true) },
            check = { session.pause(); if (model.checkReview(session.bookmark())) session.lockControls(true) })
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ReportPage(
    state: ReportState,
    mediaClient: OkHttpClient,
    playback: ReplayControls?,
    mode: RunMode,
    tab: Int,
    selectTab: (Int) -> Unit,
    fullscreen: Boolean,
    toggleFullscreen: () -> Unit,
    back: () -> Unit,
    ask: (String, String) -> Unit,
    retry: (CoachTurn) -> Unit,
    switch: () -> Unit,
    refresh: () -> Unit,
    initialRallyPanel: Int = 0,
    initialBodyItem: Int = 0,
    initialCollapsed: Boolean = false,
    initialCoachClip: String? = null,
    initialCoachOffsetPx: Int = 0,
    resumeNotice: String? = null, initialSide: String? = null, onSideSelected: (String?) -> Unit = {},
    rallyContext: RallyReviewContext? = null, onRallyContext: ((RallyReviewContext) -> RallyReviewContext) -> Unit = {},
    reviewPreview: Boolean = false, reviewAction: ((ReviewOp, String?, Long?) -> Unit)? = null,
    identity: ReportIdentity? = null,
    openPersonalPractice: (() -> Unit)? = null,
    videoSurface: @Composable () -> Unit,
) {
    val report = state.report
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    val keyboardVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val focus = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    var collapsed by rememberSaveable(report?.id) { mutableStateOf(initialCollapsed) }
    var info by rememberSaveable(report?.id) { mutableStateOf(false) }
    val practiceSession = playback as? ReplaySession
    val practiceKey = report?.let(::PracticeReportKey)
    var practiceOpen by remember(practiceSession, mode, practiceKey) { mutableStateOf(false) }
    var storedProgress by remember(practiceSession, mode) {
        mutableStateOf(practiceKey?.let { PracticeProgress(it) })
    }
    val practiceProgress = practiceKey?.let { storedProgress?.forReport(it) ?: PracticeProgress(it) }
    SideEffect { if (storedProgress != practiceProgress) storedProgress = practiceProgress }
    val questions = remember(report, mode) {
        when {
            report == null -> emptyList()
            mode == RunMode.OFFLINE_DEMO && BuildConfig.DEBUG -> teachingQuestions(report)
            mode.isReal && !report.localDemo -> report.observationQuestions()
            else -> emptyList()
        }
    }
    fun returnToReview() {
        practiceSession?.endPractice()
        practiceOpen = false
    }
    BackHandler(practiceOpen) { returnToReview() }
    LaunchedEffect(state.loading, state.reviewing) {
        if (practiceOpen && (state.loading || state.reviewing)) returnToReview()
    }
    val savedTabs = key(report?.revision, report?.scope) { rememberSaveableStateHolder() }
    var browseRallyId by remember(report?.id, report?.revision, report?.scope) { mutableStateOf<String?>(null) }
    val modeText = when (mode) {
        RunMode.OFFLINE_DEMO -> "演示数据 · 构造统计与讲解"
        RunMode.HTTP_MOCK -> "HTTP Mock · 模拟数据"
        else -> mode.label + if (report?.demoNotice != null) " · 构造预览" else ""
    }

    Column(Modifier.fillMaxSize().navigationBarsPadding().imePadding()) {
        if (!fullscreen) {
            TopAppBar(
                title = {
                    Column {
                        Text(if (practiceOpen) "预判练习" else report?.title ?: if (mode.isReal) "比赛报告" else "示例比赛报告",
                            style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(modeText, style = MaterialTheme.typography.labelSmall, color = if (mode.isReal) Muted else CourtGreen,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                },
                navigationIcon = { IconButton(if (practiceOpen) ::returnToReview else back) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, if (practiceOpen) "返回复盘" else "返回比赛")
                } },
                actions = {
                    if (practiceOpen) TextButton(::returnToReview) { Text("返回复盘") }
                    else if (report != null) TextButton({ info = true }) { Text("报告信息") }
                },
            )
        }
        if (report == null || playback == null) {
            Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) {
                if (state.loading) CircularProgressIndicator()
                else if (state.retryAllowed) MessageCard(state.error ?: "暂无报告", "重试", refresh)
                else MessageCard(state.error ?: "报告不可用", "返回比赛", back)
            }
        } else {
            if (!fullscreen && resumeNotice != null) Text(resumeNotice, Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
                color = Muted, style = MaterialTheme.typography.bodySmall)
            val reveal by rememberUpdatedState<() -> Unit>({
                collapsed = false
                focus.clearFocus()
                keyboard?.hide()
            })
            val session = remember(playback, report.id) {
                object : ReplayControls by playback {
                    override fun seekSource(target: Long) {
                        if (playback.canSeekSource(target)) {
                            reveal()
                            playback.seekSource(target)
                        }
                    }

                    override fun seekEvidence(target: Long, context: LocationContext) {
                        if (playback.canSeekSource(target)) {
                            reveal()
                            playback.seekEvidence(target, context)
                        }
                    }

                    override fun playSourceWindow(window: ReplayWindow) {
                        if (playback.canSeekSource(window.endMs)) {
                            reveal()
                            playback.playSourceWindow(window)
                        }
                    }
                }
            }
            val latestSurface by rememberUpdatedState(videoSurface)
            val sharedSurface = remember(playback) { movableContentOf { latestSurface() } }
            LaunchedEffect(keyboardVisible, playback) {
                if (keyboardVisible && playback.hasPlaybackIntent) playback.pause()
            }
            val rallies = remember(report) { report.rallies.sortedBy(Rally::startMs) }
            val timeline = remember(report) { rallies.flatMap(report::timeline).sortedBy(TimedEvent::ms) }
            val previous by remember(timeline, session) {
                derivedStateOf { timeline.lastOrNull { it.ms < session.sourcePosition }?.ms }
            }
            val next by remember(timeline, session) {
                derivedStateOf { timeline.firstOrNull { it.ms > session.sourcePosition }?.ms }
            }
            val finding = remember(report, session.sourceDuration) {
                report.visibleFindings().firstNotNullOfOrNull { card ->
                    if (card.title.isBlank()) null else report.findingEvidence(card).firstNotNullOfOrNull { clip ->
                        resolveEvidence(clip, rallies, session.sourceDuration)?.let { card to it }
                    }
                }
            }
            val video: @Composable (Boolean, Boolean) -> Unit = { full, bounded ->
                Column(Modifier.fillMaxWidth().then(if (bounded) Modifier.fillMaxHeight() else Modifier)) {
                    if (session.hasAnalysis) {
                        val mapping = report.videoTimeline
                        Row(Modifier.padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterChip(session.track == VideoTrack.SOURCE, { session.selectTrack(VideoTrack.SOURCE) },
                                label = { Text("原片") }, enabled = session.canSelectTrack(VideoTrack.SOURCE))
                            FilterChip(session.track == VideoTrack.ANALYSIS, { session.selectTrack(VideoTrack.ANALYSIS) },
                                label = { Text("分析成片") }, enabled = session.canSelectTrack(VideoTrack.ANALYSIS))
                            if (mapping?.status == "verified") {
                                TextButton({
                                    session.selectTrackIndependently(if (session.track == VideoTrack.SOURCE)
                                        VideoTrack.ANALYSIS else VideoTrack.SOURCE)
                                }, enabled = session.canSelectTrack(if (session.track == VideoTrack.SOURCE) VideoTrack.ANALYSIS else VideoTrack.SOURCE),
                                    contentPadding = PaddingValues(horizontal = 4.dp)) { Text("独立切换") }
                            }
                        }
                        val mappingText = when {
                            mapping?.status == "verified" -> "已验证联动 · 无对应画面时可独立切换"
                            else -> "${mapping?.reason ?: "未提供已验证的时间映射"} · 各轨独立播放"
                        }
                        Text(mappingText, Modifier.padding(horizontal = 12.dp, vertical = 2.dp),
                            style = MaterialTheme.typography.labelSmall, color = Muted)
                    } else if (report.videoTimeline != null) {
                        Text(report.videoTimeline.reason ?: "当前没有可用分析成片", Modifier.padding(horizontal = 12.dp),
                            color = Muted, style = MaterialTheme.typography.labelSmall)
                    }
                    Box(if (bounded) Modifier.weight(1f) else Modifier.clip(RoundedCornerShape(12.dp))) {
                        ReplayPlayer(session, full,
                            previous?.takeIf(session::canSeekSource)?.let {
                                { val now = session.currentSourcePosition()
                                    timeline.lastOrNull { it.ms < now }?.let { event ->
                                        session.seekReportedShot(event.ms) {
                                            rallies.singleOrNull { it.id == event.rallyId }
                                                .locationContext(event.shot, LocationOperation.PREVIOUS_SHOT, event.rallyId)
                                        }
                                    }; Unit }
                            },
                            next?.takeIf(session::canSeekSource)?.let {
                                { val now = session.currentSourcePosition()
                                    timeline.firstOrNull { it.ms > now }?.let { event ->
                                        session.seekReportedShot(event.ms) {
                                            rallies.singleOrNull { it.id == event.rallyId }
                                                .locationContext(event.shot, LocationOperation.NEXT_SHOT, event.rallyId)
                                        }
                                    }; Unit }
                            },
                            surface = sharedSurface, fitAvailableHeight = bounded,
                            onCollapse = if (full || landscape) null else {
                                { playback.pause(); collapsed = true }
                            },
                            onFullscreen = toggleFullscreen)
                    }
                }
            }
            val body: @Composable () -> Unit = {
                Column(Modifier.fillMaxSize()) {
                    if (finding != null && !keyboardVisible) {
                        val (card, replay) = finding
                        TextButton(
                            { session.playSourceWindow(replay) },
                            Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                            enabled = session.canSeekSource(replay.endMs),
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            if (replay.shots.size > 1) {
                                Icon(Icons.Default.PlayArrow, contentDescription = null, modifier = Modifier.size(20.dp))
                                Spacer(Modifier.width(4.dp))
                            }
                            Text((if (replay.shots.size == 1) "定位单拍" else "回放${if (replay.shots.size == 3) "三" else replay.shots.size}拍") +
                                " · ${card.title}" + (card.sampleSize?.let { "（样本 $it）" }.orEmpty()),
                                Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.labelLarge)
                        }
                    }
                    PrimaryTabRow(selectedTabIndex = tab) {
                        listOf("数据概览", "回合复盘", if (report.usesSingleSideSummary()) "数据摘要" else "AI 教练")
                            .forEachIndexed { index, title ->
                                Tab(selected = tab == index, onClick = { selectTab(index) }, text = { Text(title) },
                                    selectedContentColor = MaterialTheme.colorScheme.primary,
                                    unselectedContentColor = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                    }
                    if (state.error != null) {
                        if (state.retryAllowed) TextButton(refresh) { Text("${state.error}  重试") }
                        else Text(state.error, Modifier.padding(horizontal = 12.dp), color = MaterialTheme.colorScheme.error)
                    } else if (state.loading || state.reviewing) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    state.reviewNotice?.let { Text(it, Modifier.padding(horizontal = 12.dp), color = Muted,
                        style = MaterialTheme.typography.bodySmall) }
                    state.reviewUnavailable?.let { Text(it, Modifier.padding(horizontal = 12.dp), color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall) }
                    if (state.reviewCheckRequired && state.review == null) {
                        TextButton(refresh, enabled = !state.loading && !state.reviewing) { Text("上次复核结果待核对 · 刷新报告") }
                    }
                    Box(Modifier.weight(1f)) {
                        savedTabs.SaveableStateProvider("${report.id}/${report.revision}/${report.scope}/$tab") {
                            when (tab) {
                                0 -> ReportOverview(report, session.sourceDuration, mediaClient, initialBodyItem, session::pause,
                                    browseRally = { id -> browseRallyId = id; selectTab(1) })
                                1 -> RallyReview(report, rallies, session, mediaClient, initialRallyPanel, initialBodyItem,
                                    rallyContext, onRallyContext, reviewPreview, reviewAction,
                                    openPractice = if (report.scope == "dual_side" && practiceSession != null &&
                                        !state.loading && !state.reviewing && (mode.isReal || mode == RunMode.OFFLINE_DEMO)) {
                                        {
                                            practiceSession.beginPractice()
                                            info = false
                                            practiceOpen = true
                                        }
                                    } else null, browseRallyId = browseRallyId, onBrowseHandled = { browseRallyId = null },
                                    identity = identity, openPersonalPractice = openPersonalPractice)
                                2 -> CoachTab(report, state, session, ask, retry, switch, refresh, initialBodyItem,
                                    initialCoachClip, initialCoachOffsetPx, initialSide, onSideSelected)
                            }
                        }
                    }
                }
            }
            when {
                practiceOpen && practiceSession != null && practiceProgress != null -> PredictionPracticePage(
                    report, questions, practiceProgress, practiceSession, landscape,
                    { storedProgress = it }, ::returnToReview, sharedSurface)
                fullscreen -> Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    if (!mode.isReal) MockLabel(Modifier.align(Alignment.End).padding(end = 12.dp),
                        if (report.localDemo) "演示数据" else "模拟数据")
                    resumeNotice?.let { Text(it, Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
                        color = Muted, style = MaterialTheme.typography.bodySmall) }
                    Box(Modifier.weight(1f)) { video(true, true) }
                }
                landscape && !keyboardVisible -> Row(Modifier.fillMaxSize().padding(horizontal = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(Modifier.weight(1f).fillMaxHeight()) { video(false, true) }
                    Box(Modifier.weight(1f)) { body() }
                }
                else -> {
                    Box(Modifier.padding(horizontal = 12.dp)) {
                        if (collapsed || keyboardVisible) CompactReplayPlayer(session, reveal)
                        else video(false, false)
                    }
                    Box(Modifier.weight(1f)) { body() }
                }
            }
        }
    }

    playback?.pendingTrackSwitch?.takeIf { !practiceOpen && report != null }?.let { target ->
        val outgoingSource = playback.track == VideoTrack.SOURCE
        AlertDialog(
            onDismissRequest = playback::dismissTrackSwitch,
            title = { Text(if (outgoingSource) "这段原片未收录到分析成片" else "此成片位置没有对应原片画面") },
            text = { Text("可继续当前视频，或独立打开另一条视频。独立切换保留两条视频各自的进度，首次打开从起点开始。") },
            confirmButton = { TextButton({ playback.selectTrackIndependently(target) },
                enabled = playback.canSelectTrack(target)) {
                Text(if (target == VideoTrack.ANALYSIS) "独立打开成片" else "独立打开原片")
            } },
            dismissButton = { TextButton(playback::dismissTrackSwitch) { Text(if (outgoingSource) "留在原片" else "留在成片") } },
        )
    }

    if (info && report != null) {
        AlertDialog(
            onDismissRequest = { info = false },
            title = { Text("报告信息") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(mode.label, color = CourtGreen)
                    Text("版本 ${report.revision} · ${scopeLabel(report.scope)}")
                    report.demoNotice?.let { Text(it, color = Muted) }
                    if (BuildConfig.DEBUG && playback != null && playback.diagnosticsSnapshot() != null) {
                        HorizontalDivider()
                        PlaybackDiagnosticsPanel(playback::diagnosticsSnapshot)
                    }
                }
            },
            confirmButton = { TextButton({ info = false }) { Text("关闭") } },
        )
    }
}

@Composable
internal fun PlaybackDiagnosticsPanel(snapshot: () -> PlaybackDiagnosticsSnapshot?, initiallyExpanded: Boolean = false) {
    var expanded by remember { mutableStateOf(initiallyExpanded) }
    var value by remember { mutableStateOf(if (initiallyExpanded) snapshot() else null) }
    TextButton({
        expanded = !expanded
        if (expanded) value = snapshot()
    }, contentPadding = PaddingValues(horizontal = 4.dp)) {
        Text(if (expanded) "收起播放诊断" else "播放诊断（Debug）")
    }
    if (expanded) {
        value?.let { stats ->
            Text("最近一次定位", style = MaterialTheme.typography.titleMedium)
            val last = stats.recentLocations.firstOrNull()
            if (last == null) Text("尚未主动定位", color = Muted)
            else {
                Text("#${last.sequence} · 媒体代次 ${last.mediaGeneration} · ${last.operationLabel()} · ${last.status.label}")
                val identification = listOfNotNull(last.context.rallyId?.let { "回合 $it" }, last.context.shotLabel)
                if (identification.isNotEmpty()) Text(identification.joinToString(" · "))
                Text("服务端原片 fps · ${last.context.sourceFps ?: "未知"}")
                Text("目标 T · ${diagnosticMs(last.targetMs)}    实际发送 · ${diagnosticMs(last.sentMs)}")
                Text("播放器位置 C · ${diagnosticMs(last.positionMs)}    C−T · ${signedMs(last.positionDeltaMs)}")
                Text("待渲染帧时间 F · ${decimalMs(last.candidateMs)}")
                Text("候选帧时间差 F−T · ${signedDecimalMs(last.candidateDeltaMs)}")
                Text("帧状态 · ${last.frameStatus.label}")
                Text("就绪等待 · ${diagnosticMs(last.readyMs)}    实际显示帧 P · 未测")
                Text("候选帧来自渲染前回调。实际屏幕呈现、触球参考及其误差留待逐帧人工核对。",
                    color = Muted, style = MaterialTheme.typography.bodySmall)
                if (stats.recentLocations.size > 1) {
                    Text("本会话近期定位", style = MaterialTheme.typography.labelLarge)
                    stats.recentLocations.drop(1).forEach { item ->
                        Text("#${item.sequence} · ${item.operationLabel()} · ${item.status.label} · ${item.context.rallyId?.let { "回合 $it" } ?: "—"} ${item.context.shotLabel.orEmpty()} · fps ${item.context.sourceFps ?: "未知"}",
                            style = MaterialTheme.typography.bodySmall)
                        Text("T ${diagnosticMs(item.targetMs)} · C ${diagnosticMs(item.positionMs)} · F ${decimalMs(item.candidateMs)} · C−T ${signedMs(item.positionDeltaMs)} · F−T ${signedDecimalMs(item.candidateDeltaMs)} · 等待 ${diagnosticMs(item.readyMs)}",
                            style = MaterialTheme.typography.bodySmall)
                    }
                }
                HorizontalDivider()
            }
            Text("当前轨道首次出画 · ${stats.firstFrameMs?.let { "$it ms" } ?: "未测得"}")
            Text("会话累计缓冲 · ${stats.bufferCount} 次 / ${stats.bufferMs} ms")
            Text("会话视频掉帧 · ${stats.droppedFrames}")
            Text("视频编码 · ${stats.codec ?: "未识别"}")
            Text("分辨率 · ${if (stats.width != null && stats.height != null) "${stats.width} × ${stats.height}" else "未识别"}")
            Text("音轨 · ${when (stats.audio) {
                PlaybackAudio.UNKNOWN -> "待识别"
                PlaybackAudio.ABSENT -> "无音轨"
                PlaybackAudio.AVAILABLE -> "已选择音轨"
                PlaybackAudio.UNAVAILABLE -> "音轨暂不可用"
            }}")
            Text("最近常规定位回调等待 · ${if (stats.seekPending) "尚未确认就绪" else stats.lastSeekReadyMs?.let { "$it ms" } ?: "未测得"}")
            Text("首次出画从准备媒体开始计时。常规回调等待与最近一次主动定位诊断分别统计。", color = Muted,
                style = MaterialTheme.typography.bodySmall)
        } ?: Text("暂未取得播放诊断。", color = Muted)
        TextButton({ value = snapshot() }) { Text("刷新诊断") }
    }
}

private fun LocationSample.operationLabel() = "${if (track == VideoTrack.SOURCE) "原片" else "成片"} · ${context.operation.label}"
private fun diagnosticMs(value: Long?) = value?.let { "$it ms" } ?: "未获取"
private fun signedMs(value: Long?) = value?.let { if (it > 0) "+$it ms" else "$it ms" } ?: "未获取"
private fun decimalMs(value: Double?) = value?.let { String.format(java.util.Locale.ROOT, "%.3f ms", it) } ?: "未获取"
private fun signedDecimalMs(value: Double?) = value?.let { String.format(java.util.Locale.ROOT, "%+.3f ms", it) } ?: "未获取"

@Composable
internal fun MessageCard(text: String, action: String? = null, onAction: () -> Unit = {}) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(text, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (action != null) BbaOutlinedButton(onAction) { Text(action) }
        }
    }
}
