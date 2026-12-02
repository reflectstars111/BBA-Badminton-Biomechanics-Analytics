"""Editorial sports-analysis visual system for the local BBA workspace."""

WEBUI_CSS = """
:root {
    --bba-bg: #e9eae5;
    --bba-paper: #f7f6f1;
    --bba-white: #ffffff;
    --bba-ink: #111313;
    --bba-muted: #737a77;
    --bba-line: #d4d7d1;
    --bba-dark: #111515;
    --bba-orange: #f05a32;
    --bba-orange-dark: #cd3e1c;
    --bba-blue: #4368ff;
    --bba-error: #d4473f;
    --bba-radius: 8px;
    --bba-shadow: 0 14px 36px rgba(20, 25, 23, .07);
}
* {box-sizing: border-box;}
body {
    background: var(--bba-bg) !important;
    font-family: Inter, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif !important;
}
.gradio-container {
    max-width: 1180px !important;
    margin: 0 auto !important;
    padding: 18px 24px 72px !important;
    color: var(--bba-ink);
}
.bba-topbar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    min-height: 70px;
    padding: 10px 2px 18px;
    border-bottom: 1px solid #c7cac4;
}
.bba-brand {display: flex; align-items: center; gap: 14px;}
.bba-mark {
    display: grid;
    width: 54px;
    height: 42px;
    place-items: center;
    background: var(--bba-ink);
    color: var(--bba-white);
    font-size: 17px;
    font-weight: 900;
    letter-spacing: -.04em;
    transform: skew(-7deg);
}
.bba-name {display: flex; flex-direction: column; gap: 2px;}
.bba-name b {font-size: 14px; letter-spacing: .01em; color: var(--bba-ink);}
.bba-name small {font-size: 11px; color: var(--bba-muted);}
.runtime-badge {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: .13em;
    color: #5e6562;
}
.runtime-badge i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #24a96b;
    box-shadow: 0 0 0 4px rgba(36,169,107,.11);
}
.bba-intro {
    padding: 74px 0 56px;
    border-bottom: 1px solid #c7cac4;
}
.overline {
    color: var(--bba-orange);
    font-size: 11px;
    font-weight: 850;
    letter-spacing: .17em;
}
.bba-intro h1 {
    max-width: 820px;
    margin: 18px 0 20px;
    font-size: clamp(40px, 6vw, 72px);
    line-height: .98;
    letter-spacing: -.055em;
    color: var(--bba-ink);
}
.bba-intro p {
    max-width: 700px;
    margin: 0;
    font-size: 16px;
    line-height: 1.8;
    color: #5e6562;
}
.stage-rail {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    margin: 0 0 86px;
    background: var(--bba-dark);
    color: var(--bba-white);
}
.stage-node {
    position: relative;
    display: flex;
    align-items: center;
    gap: 12px;
    min-height: 76px;
    padding: 15px 20px;
    border-right: 1px solid rgba(255,255,255,.13);
}
.stage-node:last-child {border-right: 0;}
.stage-node b {color: #868e8a; font-size: 11px; font-weight: 800;}
.stage-node span {display: flex; flex-direction: column; font-size: 13px; font-weight: 750;}
.stage-node small {margin-top: 3px; color: #78807c; font-size: 8px; letter-spacing: .14em;}
.stage-node.is-current::after {
    content: "";
    position: absolute;
    right: 18px;
    bottom: 0;
    left: 18px;
    height: 3px;
    background: var(--bba-orange);
}
.stage-node.is-current b {color: var(--bba-orange);}
.stage-heading {
    display: flex;
    align-items: flex-start;
    gap: 20px;
    margin: 0 0 20px;
    padding-top: 8px;
}
.stage-heading > span {
    display: grid;
    width: 42px;
    height: 42px;
    flex: 0 0 42px;
    place-items: center;
    border: 1px solid #bfc3bd;
    border-radius: 50%;
    color: var(--bba-orange);
    font-size: 12px;
    font-weight: 850;
}
.stage-heading small {color: var(--bba-orange); font-size: 9px; font-weight: 850; letter-spacing: .17em;}
.stage-heading h2 {
    margin: 3px 0 4px;
    color: var(--bba-ink);
    font-size: 28px;
    line-height: 1.15;
    letter-spacing: -.035em;
}
.stage-heading p {margin: 0; color: var(--bba-muted); font-size: 13px;}
.workspace-panel {
    margin-bottom: 78px !important;
    padding: 24px !important;
    border: 1px solid var(--bba-line) !important;
    border-radius: var(--bba-radius) !important;
    background: var(--bba-paper) !important;
    box-shadow: var(--bba-shadow);
}
.video-upload {
    overflow: hidden;
    border: 1px solid #cdd0cb !important;
    border-radius: 5px !important;
    background: #0c0e0e !important;
}
.video-upload video {max-height: 620px; background: #0c0e0e !important;}
.panel-divider {position: relative; margin: 24px 0 18px; border-top: 1px solid var(--bba-line);}
.panel-divider span {
    position: relative;
    top: -10px;
    padding-right: 12px;
    background: var(--bba-paper);
    color: #737a77;
    font-size: 10px;
    font-weight: 800;
    letter-spacing: .12em;
}
.config-row {gap: 18px !important;}
.config-row > div {
    padding: 16px !important;
    border: 1px solid var(--bba-line) !important;
    border-radius: 5px !important;
    background: var(--bba-white) !important;
}
.privacy-note {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-top: 18px;
    padding: 13px 15px;
    border-left: 3px solid var(--bba-blue);
    background: #eceffb;
    color: #515a72;
    font-size: 12px;
}
.privacy-note b {color: #273258; white-space: nowrap;}
.calibration-panel {padding: 0 !important; overflow: hidden;}
.calibration-status {
    margin: 0 !important;
    padding: 17px 22px;
    border-bottom: 1px solid var(--bba-line);
    background: #f1f0ea;
    color: #48504c;
    font-size: 13px;
}
.court-preview {
    margin: 0 !important;
    padding: 20px !important;
    border: 0 !important;
    border-radius: 0 !important;
    background: #171a1a !important;
}
.court-preview img {max-height: 720px !important; object-fit: contain !important;}
.primary-actions {gap: 10px !important; padding: 20px 22px; border-top: 1px solid var(--bba-line);}
.primary-actions button, .manual-calibration button {
    min-height: 46px;
    border-radius: 4px !important;
    font-weight: 750 !important;
}
.manual-calibration {
    margin: 0 22px 22px !important;
    border: 1px solid var(--bba-line) !important;
    border-radius: 5px !important;
    background: var(--bba-white) !important;
}
.manual-calibration > .label-wrap {padding: 15px 17px !important; font-weight: 750 !important;}
.manual-help {padding: 4px 3px; color: #626966; font-size: 13px; line-height: 1.7;}
.line-selectors {gap: 8px !important;}
.advanced-corners {margin: 8px 0 !important; border-color: var(--bba-line) !important;}
.launch-panel {
    display: grid !important;
    grid-template-columns: 1fr 310px;
    align-items: center;
    gap: 28px !important;
    margin: -48px 0 82px !important;
    padding: 22px 24px !important;
    border: 0 !important;
    border-radius: var(--bba-radius) !important;
    background: var(--bba-dark) !important;
    color: var(--bba-white);
}
.launch-copy {display: flex; flex-direction: column; gap: 4px;}
.launch-copy small {color: var(--bba-orange); font-size: 9px; font-weight: 850; letter-spacing: .16em;}
.launch-copy b {font-size: 17px;}
.launch-copy span {color: #929a96; font-size: 12px;}
#run-button {
    min-height: 50px;
    border: 0 !important;
    border-radius: 4px !important;
    background: var(--bba-orange) !important;
    color: #fff !important;
    font-size: 14px !important;
    font-weight: 850 !important;
    box-shadow: none !important;
}
#run-button:hover {background: var(--bba-orange-dark) !important;}
#run-button:disabled {background: #3c4240 !important; color: #8d9491 !important;}
.pipeline-progress-card {
    margin: 0 0 12px;
    padding: 26px 28px;
    border: 0;
    border-radius: var(--bba-radius);
    background: var(--bba-dark);
    box-shadow: var(--bba-shadow);
    color: var(--bba-white);
}
.pipeline-progress-heading, .pipeline-progress-detail {
    display: flex;
    justify-content: space-between;
    gap: 18px;
    align-items: flex-end;
}
.progress-kicker {display: block; margin-bottom: 5px; color: #727b77; font-size: 9px; font-weight: 850; letter-spacing: .16em;}
.pipeline-progress-heading strong {display: block; color: #fff; font-size: 23px; letter-spacing: -.025em;}
.progress-percent {color: var(--bba-orange); font-size: 38px; line-height: 1; font-weight: 900; letter-spacing: -.04em;}
.pipeline-progress {
    width: 100%;
    height: 6px;
    margin-top: 22px;
    border: 0;
    border-radius: 0;
    accent-color: var(--bba-orange);
    display: block;
}
.pipeline-progress::-webkit-progress-bar {background: #313635;}
.pipeline-progress::-webkit-progress-value {background: var(--bba-orange);}
.progress-segments {display: grid; grid-template-columns: repeat(9,1fr); gap: 5px; margin-top: 9px;}
.progress-segment {height: 3px; background: #313635;}
.progress-segment.is-complete {background: var(--bba-orange);}
.progress-segment.is-active {background: var(--bba-blue);}
.pipeline-progress-detail {margin-top: 18px; color: #8e9692; font-size: 12px;}
.pipeline-progress-detail span {display: flex; flex-direction: column; gap: 3px;}
.pipeline-progress-detail small {color: #626b67; font-size: 9px; text-transform: uppercase; letter-spacing: .1em;}
.pipeline-progress-detail b {color: #c7cdca; font-weight: 650;}
.pipeline-progress-error .progress-percent {color: var(--bba-error);}
.pipeline-progress-error .pipeline-progress {accent-color: var(--bba-error);}
.stage-log {
    margin-bottom: 82px !important;
    border: 1px solid var(--bba-line) !important;
    border-radius: 5px !important;
    background: var(--bba-paper) !important;
}
.stage-log > .label-wrap {
    border-radius: 4px 4px 0 0 !important;
    background: #111313 !important;
    color: #ffffff !important;
}
.stage-log > .label-wrap span,
.stage-log > .label-wrap svg {
    color: #ffffff !important;
    stroke: #ffffff !important;
}
.report-heading {margin-top: 78px;}
.results-tabs {
    border: 1px solid var(--bba-line) !important;
    border-radius: var(--bba-radius) !important;
    background: var(--bba-paper) !important;
    box-shadow: var(--bba-shadow);
    padding: 8px 18px 22px !important;
    overflow: hidden;
}
.results-tabs .tab-nav {gap: 2px; border-bottom: 1px solid var(--bba-line) !important;}
.results-tabs .tab-nav button {
    padding: 14px 16px !important;
    border-radius: 0 !important;
    color: #747b78 !important;
    font-size: 13px;
    font-weight: 700;
}
.results-tabs .tab-nav button.selected {
    border-bottom: 2px solid var(--bba-orange) !important;
    color: var(--bba-ink) !important;
}
.results-video video {max-height: 700px; border-radius: 4px !important; background: #0c0e0e !important;}
.report-summary {padding: 18px 4px; font-size: 15px; line-height: 1.7;}
.report-summary strong {font-size: 1.06em; font-weight: 750;}
.dataframe {border-radius: 4px !important; overflow: hidden;}
/* Report tables are read at arm's length on a laptop; the previous default
   size made the per-rally numbers hard to read. */
.report-table {font-size: 14px !important;}
.report-table {
    --gr-df-table-bg-even: #ffffff;
    --gr-df-table-bg-odd: #f5f6f3;
    --gr-df-table-text: #1b211f;
    --gr-df-table-border: #d4d7d1;
    --gr-df-input-background-fill: #ffffff;
    --table-even-background-fill: #ffffff;
    --table-odd-background-fill: #f5f6f3;
    --table-even-background-fill-dark: #ffffff;
    --table-odd-background-fill-dark: #f5f6f3;
    --background-fill-primary: #ffffff;
    --background-fill-secondary: #f5f6f3;
    --body-text-color: #1b211f;
    --body-text-color-dark: #1b211f;
    --block-background-fill: #ffffff;
    --input-background-fill: #ffffff;
    background: #ffffff !important;
    color: #1b211f !important;
}
.report-table :is(.table-container, .table-wrap, table) {
    background: #ffffff !important;
    color: #1b211f !important;
}
.report-table :is(thead, thead tr, thead th) {
    background: #eceeea !important;
    color: #17201c !important;
}
.report-table tbody tr:nth-child(odd),
.report-table tbody tr:nth-child(odd) td {background: #f5f6f3 !important;}
.report-table tbody tr:nth-child(even),
.report-table tbody tr:nth-child(even) td {background: #ffffff !important;}
.report-table :is(th, td, .cell-wrap, .header-content, span, input, textarea) {
    color: #1b211f !important;
}
button.primary {border-color: var(--bba-orange) !important; background: var(--bba-orange) !important;}
button.primary:hover {background: var(--bba-orange-dark) !important;}

/* High-contrast white theme: keep dark tones only inside media itself. */
body {background: #ffffff !important;}
.gradio-container {
    --body-background-fill: #ffffff;
    --block-background-fill: #ffffff;
    --block-label-background-fill: #ffffff;
    --input-background-fill: #ffffff;
    --body-text-color: #111313;
    --body-text-color-subdued: #555d59;
    --block-label-text-color: #252928;
    --block-info-text-color: #555d59;
    background: #ffffff !important;
}
.bba-intro, .workspace-panel, .results-tabs, .stage-log,
.manual-calibration, .config-row > div {background: #ffffff !important;}
.bba-intro p, .stage-heading p, .manual-help {color: #4f5653 !important;}
.bba-name small, .runtime-badge, .panel-divider span {color: #515855;}
.stage-rail {
    border: 1px solid var(--bba-line);
    background: #ffffff;
    color: var(--bba-ink);
}
.stage-node {border-right-color: var(--bba-line);}
.stage-node b {color: #656c69;}
.stage-node span {color: var(--bba-ink);}
.stage-node small {color: #626966;}
.panel-divider span {background: #ffffff;}
.calibration-status {background: #f6f7f5; color: #343a37;}
.court-preview {background: #f1f2ef !important;}
.launch-panel {
    border: 1px solid var(--bba-line) !important;
    background: #ffffff !important;
    color: var(--bba-ink);
    box-shadow: var(--bba-shadow);
}
.launch-copy b {color: var(--bba-ink);}
.launch-copy span {color: #515855;}
#run-button:disabled {background: #e3e5e1 !important; color: #555d59 !important;}
.pipeline-progress-card {
    border: 1px solid var(--bba-line);
    background: #ffffff;
    color: var(--bba-ink);
}
.pipeline-progress-heading strong {color: var(--bba-ink);}
.progress-kicker {color: #5b625f;}
.pipeline-progress::-webkit-progress-bar, .progress-segment {background: #e2e4e0;}
.pipeline-progress-detail {color: #4f5653;}
.pipeline-progress-detail small {color: #666d69;}
.pipeline-progress-detail b {color: #303634;}
.results-tabs .tab-nav button {color: #535a57 !important;}
.privacy-note {background: #f4f6ff; color: #3f4965;}

/* Text contrast audit: every light surface uses dark text. */
.gradio-container :is(
    label,
    .block-label,
    .block-info,
    .info,
    .prose,
    p,
    li,
    dt,
    dd,
    table,
    th,
    td,
    input,
    textarea,
    select,
    [role="tab"]
) {
    color: #1b211f !important;
}
.gradio-container :is(.block-info, .info, p, li, small) {
    color: #39413e !important;
}
.gradio-container input::placeholder,
.gradio-container textarea::placeholder {color: #5f6763 !important; opacity: 1;}
.gradio-container .label-wrap,
.gradio-container .label-wrap span {color: #171c1a !important;}
.gradio-container button:not(.primary):not(:disabled) {color: #171c1a !important;}
.gradio-container button.primary,
#run-button {color: #ffffff !important;}
.bba-mark {color: #ffffff !important;}
.stage-log > .label-wrap,
.stage-log > .label-wrap span {
    background: #111313 !important;
    color: #ffffff !important;
}
.stage-log > .label-wrap svg {color: #ffffff !important; stroke: #ffffff !important;}
.stage-log .md :not(pre) > code {
    border: 1px solid #cbd0cc !important;
    background: #eef0ed !important;
    color: #17201c !important;
}
footer {display: none !important;}
@media (max-width: 820px) {
    .gradio-container {padding: 12px 12px 48px !important;}
    .bba-topbar {align-items: flex-start;}
    .bba-name b {font-size: 12px;}
    .runtime-badge {display: none;}
    .bba-intro {padding: 52px 0 40px;}
    .bba-intro h1 {font-size: 46px;}
    .stage-rail {grid-template-columns: repeat(2,1fr); margin-bottom: 58px;}
    .stage-node:nth-child(2) {border-right: 0;}
    .stage-node:nth-child(-n+2) {border-bottom: 1px solid var(--bba-line);}
    .workspace-panel {padding: 14px !important; margin-bottom: 58px !important;}
    .config-row, .line-selectors {flex-direction: column !important;}
    .launch-panel {grid-template-columns: 1fr; margin-bottom: 60px !important;}
    .stage-log {margin-bottom: 60px !important;}
    .report-heading {margin-top: 58px;}
}
@media (max-width: 520px) {
    .bba-name b {max-width: 210px;}
    .bba-intro h1 {font-size: 38px;}
    .bba-intro p {font-size: 14px;}
    .stage-node {padding: 13px 12px;}
    .stage-heading {gap: 13px;}
    .stage-heading h2 {font-size: 24px;}
    .primary-actions {flex-direction: column !important; padding: 14px;}
    .pipeline-progress-heading, .pipeline-progress-detail {align-items: flex-start; flex-direction: column;}
    .results-tabs {padding: 6px 10px 16px !important;}
}

/* Codex-inspired workspace shell: quiet canvas, fixed navigation, focused content. */
:root {
    --bba-bg: #f7f7f8;
    --bba-paper: #ffffff;
    --bba-white: #ffffff;
    --bba-ink: #202123;
    --bba-muted: #6b6d70;
    --bba-line: #e5e5e5;
    --bba-dark: #2f2f2f;
    --bba-orange: #2f2f2f;
    --bba-orange-dark: #171717;
    --bba-blue: #6b7280;
    --bba-radius: 12px;
    --bba-shadow: 0 1px 2px rgba(0, 0, 0, .04);
}
html {scroll-behavior: smooth;}
body {background: var(--bba-bg) !important; color: var(--bba-ink) !important;}
.gradio-container {
    width: 100% !important;
    max-width: 1440px !important;
    min-height: 100vh;
    margin: 0 auto !important;
    padding: 0 48px 96px 318px !important;
    background: var(--bba-bg) !important;
}
.codex-sidebar {
    position: fixed;
    z-index: 20;
    top: 0;
    bottom: 0;
    left: 0;
    display: flex;
    width: 270px;
    flex-direction: column;
    padding: 18px 14px 16px;
    border-right: 1px solid #e3e3e3;
    background: #f0f0f0;
    color: #343537;
}
.codex-sidebar a {color: inherit; text-decoration: none;}
.codex-side-brand {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 5px 8px 28px;
}
.codex-logo {
    display: grid;
    width: 30px;
    height: 30px;
    place-items: center;
    border-radius: 9px;
    background: #202123;
    color: #fff;
    font-size: 16px;
    font-weight: 800;
}
.codex-side-brand span:last-child {display: flex; flex-direction: column; gap: 1px;}
.codex-side-brand b {font-size: 14px; letter-spacing: -.01em;}
.codex-side-brand small {color: #77797b; font-size: 10px;}
.codex-new-analysis {
    display: flex;
    align-items: center;
    gap: 9px;
    margin: 0 2px 22px;
    padding: 10px 12px;
    border: 1px solid #d5d5d5;
    border-radius: 9px;
    background: #fafafa;
    box-shadow: 0 1px 2px rgba(0, 0, 0, .03);
    font-size: 13px;
    font-weight: 650;
}
.codex-new-analysis:hover {background: #fff; border-color: #bdbdbd;}
.codex-new-analysis span {font-size: 20px; line-height: 12px; font-weight: 400;}
.codex-side-nav {display: flex; flex-direction: column; gap: 3px;}
.codex-side-nav a {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 10px 12px;
    border-radius: 8px;
    color: #626467;
    font-size: 13px;
}
.codex-side-nav a:hover {background: #e6e6e6; color: #202123;}
.codex-side-nav a.is-active {background: #e1e1e1; color: #202123; font-weight: 650;}
.nav-icon {width: 17px; color: #77797b; text-align: center; font-size: 16px;}
.codex-sidebar-spacer {flex: 1;}
.codex-system-card {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 8px 2px 15px;
    padding: 11px 12px;
    border: 1px solid #dedede;
    border-radius: 9px;
    background: rgba(255, 255, 255, .5);
}
.codex-system-card i {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #1a9b67;
    box-shadow: 0 0 0 3px rgba(26, 155, 103, .12);
}
.codex-system-card span {display: flex; flex-direction: column; gap: 2px;}
.codex-system-card b {font-size: 12px; font-weight: 650;}
.codex-system-card small, .codex-side-footer small {color: #85878a; font-size: 10px;}
.codex-side-footer {padding: 0 8px; color: #77797b; font-size: 11px; line-height: 1.6;}
.codex-side-footer small {display: block;}
.bba-topbar,
.bba-intro,
.stage-rail,
.stage-heading,
.workspace-panel,
.launch-panel,
.pipeline-progress-card,
.stage-log,
.report-heading,
.results-tabs {max-width: 1020px; margin-left: auto; margin-right: auto;}
.bba-topbar {
    min-height: 62px;
    padding: 16px 0 13px;
    border-bottom: 1px solid #e8e8e8;
}
.bba-brand {gap: 10px;}
.bba-mark {width: 34px; height: 30px; border-radius: 8px; transform: none; font-size: 12px;}
.bba-name b {font-size: 13px; font-weight: 650;}
.bba-name small {font-size: 10px;}
.runtime-badge {font-size: 9px; letter-spacing: .1em;}
.bba-intro {padding: 54px 0 34px; border-bottom: 0;}
.overline {color: #77797b; font-size: 10px; letter-spacing: .14em;}
.bba-intro h1 {
    max-width: 700px;
    margin: 14px 0 12px;
    color: #202123;
    font-size: clamp(34px, 4vw, 50px);
    font-weight: 650;
    letter-spacing: -.055em;
}
.bba-intro p {max-width: 620px; font-size: 14px; line-height: 1.65; color: #77797b !important;}
.stage-rail {
    margin-bottom: 54px;
    overflow: hidden;
    border: 1px solid #e1e1e1;
    border-radius: 12px;
    background: #fff;
    box-shadow: var(--bba-shadow);
}
.stage-node {min-height: 62px; padding: 12px 16px; border-right-color: #ededed;}
.stage-node span {font-size: 12px; font-weight: 650;}
.stage-node small {font-size: 8px; color: #999b9d;}
.stage-node.is-current::after {right: 16px; bottom: 0; left: 16px; height: 2px; background: #202123;}
.stage-node.is-current b {color: #202123;}
.stage-heading {gap: 14px; margin-bottom: 13px; padding-top: 0;}
.stage-heading > span {width: 30px; height: 30px; flex-basis: 30px; border: 1px solid #d7d7d7; color: #55575a; font-size: 10px;}
.stage-heading small {color: #85878a; font-size: 8px; letter-spacing: .14em;}
.stage-heading h2 {margin: 2px 0 3px; font-size: 21px; font-weight: 650; letter-spacing: -.03em;}
.stage-heading p {font-size: 12px; color: #7c7e80 !important;}
.workspace-panel {
    margin-bottom: 56px !important;
    padding: 18px !important;
    border: 1px solid #e1e1e1 !important;
    border-radius: 13px !important;
    background: #fff !important;
    box-shadow: var(--bba-shadow);
}
.video-upload {border: 1px solid #e2e2e2 !important; border-radius: 9px !important; background: #f5f5f5 !important;}
.video-upload video {max-height: 560px; border-radius: 8px;}
.panel-divider {margin: 20px 0 14px; border-color: #ededed;}
.panel-divider span {background: #fff; color: #85878a; font-size: 9px; letter-spacing: .1em;}
.config-row {gap: 10px !important;}
.config-row > div {padding: 13px !important; border: 1px solid #e5e5e5 !important; border-radius: 9px !important;}
.privacy-note {margin-top: 13px; padding: 11px 13px; border-left: 2px solid #b7b9bb; background: #f7f7f8; color: #707275; font-size: 11px;}
.privacy-note b {color: #36383a;}
.calibration-panel {padding: 0 !important;}
.calibration-status {padding: 14px 18px; border-bottom-color: #e9e9e9; background: #fafafa; font-size: 12px;}
.court-preview {padding: 14px !important; background: #f4f4f4 !important;}
.primary-actions {padding: 14px 18px; border-top-color: #e9e9e9;}
.primary-actions button, .manual-calibration button {min-height: 40px; border-radius: 8px !important; font-size: 12px !important;}
.manual-calibration {margin: 0 18px 18px !important; border-color: #e5e5e5 !important; border-radius: 9px !important;}
.launch-panel {
    display: grid !important;
    grid-template-columns: 1fr 250px;
    gap: 22px !important;
    margin: -28px auto 58px !important;
    padding: 16px 18px !important;
    border: 1px solid #e1e1e1 !important;
    border-radius: 12px !important;
    background: #fff !important;
    box-shadow: var(--bba-shadow);
}
.launch-copy small {color: #85878a; font-size: 8px; letter-spacing: .13em;}
.launch-copy b {font-size: 14px; font-weight: 650; color: #202123;}
.launch-copy span {font-size: 11px; color: #85878a;}
#run-button {min-height: 42px; border-radius: 8px !important; background: #202123 !important; font-size: 12px !important;}
#run-button:hover {background: #000 !important;}
#run-button:disabled {background: #e6e6e6 !important; color: #77797b !important;}
.pipeline-progress-card {margin-bottom: 10px; padding: 20px 22px; border: 1px solid #e1e1e1; border-radius: 12px; background: #fff; box-shadow: var(--bba-shadow);}
.pipeline-progress-heading strong {font-size: 19px; font-weight: 650;}
.progress-kicker {color: #85878a; font-size: 8px;}
.progress-percent {color: #202123; font-size: 30px;}
.pipeline-progress {height: 5px; margin-top: 17px; accent-color: #202123;}
.pipeline-progress::-webkit-progress-bar, .progress-segment {background: #ededed;}
.pipeline-progress::-webkit-progress-value, .progress-segment.is-complete {background: #202123;}
.progress-segment.is-active {background: #8a8c8f;}
.pipeline-progress-detail {margin-top: 14px; color: #77797b; font-size: 11px;}
.pipeline-progress-detail small {color: #9a9c9e; font-size: 8px;}
.pipeline-progress-detail b {color: #505255; font-weight: 600;}
.stage-log {margin-bottom: 56px !important; border: 1px solid #e1e1e1 !important; border-radius: 10px !important; background: #fff !important;}
.stage-log > .label-wrap {background: #fff !important; color: #4c4e50 !important;}
.stage-log > .label-wrap span, .stage-log > .label-wrap svg {color: #4c4e50 !important; stroke: #4c4e50 !important;}
.report-heading {margin-top: 58px;}
.results-tabs {padding: 7px 15px 18px !important; border: 1px solid #e1e1e1 !important; border-radius: 12px !important; background: #fff !important; box-shadow: var(--bba-shadow);}
.results-tabs .tab-nav {border-bottom-color: #ededed !important;}
.results-tabs .tab-nav button {padding: 12px 13px !important; color: #85878a !important; font-size: 12px; font-weight: 600;}
.results-tabs .tab-nav button.selected {border-bottom: 2px solid #202123 !important; color: #202123 !important;}
.report-summary {padding: 14px 2px;}
.report-table {border-color: #e4e4e4 !important;}
button.primary, .gradio-container button.primary {border-color: #202123 !important; background: #202123 !important;}
button.primary:hover, .gradio-container button.primary:hover {background: #000 !important;}
@media (max-width: 820px) {
    .gradio-container {padding: 0 14px 56px !important;}
    .codex-sidebar {position: relative; width: auto; min-height: 0; padding: 12px 2px; border-right: 0; border-bottom: 1px solid #e3e3e3; background: transparent;}
    .codex-side-brand {padding: 2px 5px 12px;}
    .codex-new-analysis {margin: 0 0 9px;}
    .codex-side-nav {flex-direction: row;}
    .codex-side-nav a {flex: 1; justify-content: center; padding: 8px 5px; font-size: 11px;}
    .codex-side-nav .nav-icon {display: none;}
    .codex-sidebar-spacer, .codex-system-card, .codex-side-footer {display: none;}
    .bba-topbar {padding-top: 13px;}
    .bba-intro {padding: 38px 0 28px;}
    .bba-intro h1 {font-size: 40px;}
    .stage-rail {grid-template-columns: repeat(2, 1fr); margin-bottom: 42px;}
    .stage-node:nth-child(2) {border-right: 0;}
    .stage-node:nth-child(-n+2) {border-bottom: 1px solid #ededed;}
    .launch-panel {grid-template-columns: 1fr; margin-bottom: 46px !important;}
}

/* Final visual polish for the Codex-like workspace. */
body,
.gradio-container,
.gradio-container button,
.gradio-container input,
.gradio-container textarea,
.gradio-container select {
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI",
        "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif !important;
    -webkit-font-smoothing: antialiased;
    text-rendering: optimizeLegibility;
}
body {background: #ffffff !important;}
.gradio-container {
    max-width: 1480px !important;
    padding: 0 64px 110px 326px !important;
    background: #ffffff !important;
}
.codex-sidebar {
    width: 272px;
    padding: 20px 15px 17px;
    border-right: 1px solid #ededed;
    background: #f7f7f8;
}
.codex-side-brand {padding: 3px 9px 30px; gap: 11px;}
.codex-logo {
    width: 29px;
    height: 29px;
    border-radius: 8px;
    background: #202123;
    font-size: 14px;
    letter-spacing: -.04em;
}
.codex-side-brand b {font-size: 13px; font-weight: 700; letter-spacing: -.01em;}
.codex-side-brand small {font-size: 10px; color: #8a8b8d;}
.codex-new-analysis {
    gap: 9px;
    margin: 0 1px 22px;
    padding: 10px 12px;
    border: 1px solid #e4e4e5;
    border-radius: 8px;
    background: #ffffff;
    color: #343537;
    box-shadow: 0 1px 2px rgba(0,0,0,.025);
    font-size: 12px;
    font-weight: 600;
}
.codex-new-analysis:hover {border-color: #c8c9ca; background: #fff;}
.new-analysis-icon, .nav-icon {display: inline-flex; align-items: center; justify-content: center;}
.new-analysis-icon {width: 16px; height: 16px;}
.new-analysis-icon svg {width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-width: 1.5;}
.codex-side-nav {gap: 2px;}
.codex-side-nav a {
    gap: 11px;
    padding: 9px 11px;
    border-radius: 7px;
    color: #77797c;
    font-size: 12px;
    font-weight: 450;
}
.codex-side-nav a.is-active {background: #e9e9ea; color: #2b2c2e; font-weight: 600;}
.codex-side-nav a:hover {background: #ededee; color: #2b2c2e;}
.nav-icon {width: 16px; height: 16px; color: #85878a;}
.nav-icon svg {width: 16px; height: 16px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.25;}
.codex-side-nav a.is-active .nav-icon {color: #3d3f41;}
.codex-system-card {margin: 8px 1px 15px; padding: 10px 11px; border-color: #e6e6e7; background: #fff;}
.codex-system-card b {font-size: 11px; font-weight: 600;}
.codex-system-card small {font-size: 9px;}
.codex-side-footer {padding: 0 7px; color: #999a9c; font-size: 10px;}
.bba-topbar {min-height: 58px; padding: 17px 0 12px; border-bottom: 0;}
.bba-topbar .bba-mark {display: none;}
.bba-topbar .bba-brand {gap: 0;}
.bba-topbar .bba-name b {font-size: 12px; color: #7b7d80; font-weight: 500;}
.bba-topbar .bba-name small {display: none;}
.runtime-badge {font-size: 8px; color: #9a9b9d; letter-spacing: .08em;}
.runtime-badge i {width: 6px; height: 6px; box-shadow: none;}
.bba-intro {padding: 76px 0 38px; text-align: center;}
.bba-intro .overline {color: #9a9b9d; font-size: 9px; font-weight: 600; letter-spacing: .15em;}
.bba-intro h1 {
    max-width: 680px;
    margin: 14px auto 13px;
    font-size: clamp(34px, 4vw, 46px);
    font-weight: 650;
    letter-spacing: -.065em;
}
.bba-intro p {max-width: 540px; margin: 0 auto; color: #85878a !important; font-size: 13px; line-height: 1.7;}
.stage-rail {margin-bottom: 62px; border-color: #ebebec; border-radius: 10px; box-shadow: none;}
.stage-node {min-height: 58px; padding: 11px 15px;}
.stage-node b {font-size: 10px; color: #a1a2a4; font-weight: 600;}
.stage-node span {font-size: 11px; font-weight: 600;}
.stage-node small {margin-top: 2px; font-size: 7px; letter-spacing: .12em;}
.stage-node.is-current::after {right: 15px; left: 15px; height: 2px; background: #343537;}
.stage-node.is-current b {color: #343537;}
.stage-heading {gap: 12px; margin-bottom: 12px;}
.stage-heading > span {width: 27px; height: 27px; flex-basis: 27px; border-color: #e0e0e1; color: #77797b; font-size: 9px;}
.stage-heading small {color: #a0a1a3; font-size: 7px; font-weight: 650; letter-spacing: .13em;}
.stage-heading h2 {font-size: 19px; font-weight: 650; letter-spacing: -.035em;}
.stage-heading p {font-size: 11px; color: #929497 !important;}
.workspace-panel {margin-bottom: 52px !important; padding: 16px !important; border-color: #ebebec !important; border-radius: 12px !important; box-shadow: 0 1px 3px rgba(0,0,0,.025);}
.video-upload {border-color: #e7e7e8 !important; border-radius: 8px !important; background: #fafafa !important;}
.video-upload video {border-radius: 7px;}
.panel-divider {margin: 18px 0 13px; border-color: #f0f0f0;}
.panel-divider span {font-size: 8px; color: #a0a1a3;}
.config-row {gap: 9px !important;}
.config-row > div {padding: 12px !important; border-color: #eeeeef !important; border-radius: 8px !important;}
.config-row label, .config-row .block-label {font-size: 11px !important; font-weight: 600 !important;}
.config-row .block-info {font-size: 10px !important; color: #999a9c !important;}
.privacy-note {margin-top: 12px; padding: 10px 12px; border-left: 2px solid #d3d4d5; background: #fafafa; color: #888a8c; font-size: 10px;}
.privacy-note b {color: #55575a;}
.launch-panel {grid-template-columns: 1fr 224px; margin: -25px auto 55px !important; padding: 14px 16px !important; border-color: #ebebec !important; border-radius: 11px !important; box-shadow: 0 1px 3px rgba(0,0,0,.025);}
.launch-copy {gap: 3px;}
.launch-copy small {font-size: 7px; color: #9a9b9d; letter-spacing: .12em;}
.launch-copy b {font-size: 13px; font-weight: 600;}
.launch-copy span {font-size: 10px; color: #999a9c;}
#run-button {min-height: 40px; border-radius: 8px !important; background: #2f3032 !important; font-size: 11px !important; font-weight: 600 !important;}
#run-button:hover {background: #171819 !important;}
.pipeline-progress-card {padding: 18px 20px; border-color: #ebebec; border-radius: 11px; box-shadow: 0 1px 3px rgba(0,0,0,.025);}
.pipeline-progress-heading strong {font-size: 17px; font-weight: 650;}
.progress-kicker {font-size: 7px; color: #9a9b9d; letter-spacing: .13em;}
.progress-percent {font-size: 27px; font-weight: 650; color: #38393b;}
.pipeline-progress {height: 4px; margin-top: 15px;}
.pipeline-progress::-webkit-progress-value, .progress-segment.is-complete {background: #38393b;}
.pipeline-progress-detail {margin-top: 13px; font-size: 10px;}
.pipeline-progress-detail small {font-size: 7px;}
.pipeline-progress-detail b {font-weight: 550;}
.stage-log {margin-bottom: 52px !important; border-color: #ebebec !important; border-radius: 9px !important; box-shadow: none;}
.stage-log > .label-wrap {padding: 12px 14px !important;}
.report-heading {margin-top: 54px;}
.results-tabs {padding: 6px 13px 16px !important; border-color: #ebebec !important; border-radius: 11px !important; box-shadow: 0 1px 3px rgba(0,0,0,.025);}
.results-tabs .tab-nav button {padding: 11px 12px !important; font-size: 11px;}
.results-video video {border-radius: 8px !important;}
.report-summary {padding: 13px 1px; font-size: 12px;}
.report-table {font-size: 11px !important;}
@media (max-width: 820px) {
    .gradio-container {padding: 0 14px 60px !important;}
    .codex-sidebar {width: auto; padding: 12px 2px;}
    .codex-side-brand {padding: 2px 5px 13px;}
    .bba-intro {padding: 50px 0 30px;}
    .bba-intro h1 {font-size: 38px;}
}

.page-intro, .page-rail, .page-upload-heading, .upload-panel,
.page-calibration-heading, .calibration-panel, .launch-panel,
.page-process-heading, .page-process-progress, .stage-log,
.page-report-heading, .page-report-tabs {
    transition: opacity .18s ease, transform .18s ease;
}
.page-intro, .page-rail {display: none !important;}
.page-upload-heading,
.page-calibration-heading,
.page-process-heading,
.page-report-heading {
    margin-top: 68px;
    margin-bottom: 18px;
}
.stage-heading h2 {font-size: 24px; letter-spacing: -.045em;}
.stage-heading p {max-width: 580px; font-size: 12px;}
.workspace-panel {box-shadow: none;}
.upload-panel, .calibration-panel, .page-process-progress, .stage-log, .page-report-tabs, .launch-panel {
    max-width: 860px;
}
.manual-calibration {
    margin: 0 18px 18px !important;
    padding: 16px 17px 17px !important;
    border: 1px solid #eeeeef !important;
    border-radius: 9px !important;
    background: #fafafa !important;
}
.manual-calibration-title,
.advanced-corners-title,
.stage-log-title {
    margin: 0 0 10px !important;
    color: #45474a !important;
    font-size: 12px !important;
    font-weight: 600 !important;
}
.manual-help {padding: 0 0 9px; color: #888a8d !important; font-size: 10px; line-height: 1.6;}
.advanced-corners {
    margin: 12px 0 10px !important;
    padding-top: 12px !important;
    border-top: 1px solid #ededee !important;
}
.advanced-corners-title {font-size: 10px !important; color: #85878a !important;}
.stage-log {
    margin-top: 0 !important;
    margin-bottom: 52px !important;
    padding: 15px 17px !important;
    border: 1px solid #ebebec !important;
    border-radius: 9px !important;
    background: #fff !important;
}
.stage-log-title {padding-bottom: 10px; border-bottom: 1px solid #f0f0f1;}
.stage-log .prose {font-size: 11px !important;}
.launch-panel {box-shadow: none;}
.panel-divider {display: none !important;}
.upload-panel {background: #ffffff !important; border-color: #ebebec !important;}
.config-row > div {background: #ffffff !important;}

/* Native paged workspace — final overrides. */
html, body {background: #ffffff !important; color-scheme: light !important;}
.gradio-container {
    --body-background-fill: #ffffff;
    --background-fill-primary: #ffffff;
    --background-fill-secondary: #f7f7f8;
    --block-background-fill: #ffffff;
    --block-label-background-fill: #ffffff;
    --input-background-fill: #ffffff;
    --button-secondary-background-fill: #ffffff;
    --button-secondary-background-fill-hover: #f3f3f4;
    --button-secondary-text-color: #202123;
    --button-primary-background-fill: #202123;
    --button-primary-background-fill-hover: #000000;
    --button-primary-text-color: #ffffff;
    --border-color-primary: #e5e5e6;
    --body-text-color: #202123;
    --body-text-color-subdued: #7a7c7f;
    max-width: none !important;
    min-height: 100vh;
    padding: 0 48px 40px 306px !important;
    background: #ffffff !important;
}
.codex-sidebar, .page-intro, .page-rail {display: none !important;}
.bba-topbar {
    max-width: 980px;
    min-height: 56px;
    margin: 0 auto;
    padding: 18px 0;
    border: 0;
}
.native-sidebar {
    position: fixed !important;
    z-index: 30;
    inset: 0 auto 0 0;
    width: 258px !important;
    min-width: 258px !important;
    padding: 94px 14px 18px !important;
    border: 0 !important;
    border-right: 1px solid #e8e8e9 !important;
    background: #f7f7f8 !important;
    box-shadow: none !important;
}
.native-sidebar::before {
    content: "BBA  ·  Badminton Analytics";
    position: absolute;
    top: 28px;
    left: 24px;
    color: #202123;
    font-size: 13px;
    font-weight: 700;
}
.native-sidebar .nav-button {
    min-height: 38px !important;
    justify-content: flex-start !important;
    padding: 0 12px !important;
    border: 0 !important;
    border-radius: 8px !important;
    background: transparent !important;
    color: #636568 !important;
    box-shadow: none !important;
    font-size: 12px !important;
    font-weight: 500 !important;
    text-align: left !important;
}
.native-sidebar .nav-button:hover {background: #ededee !important; color: #202123 !important;}
.native-sidebar .nav-button:first-child {margin-bottom: 12px; border: 1px solid #e1e1e2 !important; background: #fff !important; color: #202123 !important; font-weight: 600 !important;}
.workflow-page {
    max-width: 980px !important;
    height: calc(100vh - 72px);
    min-height: 680px;
    margin: 0 auto !important;
    overflow: auto;
    padding: 40px 10px 32px !important;
    border: 0 !important;
    background: #ffffff !important;
    box-shadow: none !important;
    scrollbar-width: thin;
}
.workflow-page > .stage-heading {margin: 0 0 24px !important;}
.stage-heading > span {display: none !important;}
.stage-heading small {color: #909296 !important; font-size: 9px !important; letter-spacing: .14em;}
.stage-heading h2 {margin: 5px 0 5px; color: #202123 !important; font-size: 28px; font-weight: 650;}
.stage-heading p {color: #898b8e !important; font-size: 12px;}
.workspace-panel, .upload-panel, .calibration-panel, .launch-panel,
.pipeline-progress-card, .stage-log, .results-tabs, .manual-calibration {
    border-color: #e8e8e9 !important;
    background: #ffffff !important;
    box-shadow: none !important;
}
.workspace-panel {margin: 0 !important; padding: 16px !important; border-radius: 12px !important;}
.video-upload {border: 1px solid #e8e8e9 !important; background: #fafafa !important;}
.config-row > div {border: 1px solid #e8e8e9 !important; background: #fff !important;}
.config-row label, .config-row span, .config-row p {color: #202123 !important;}
.config-row label:has(input) {
    border: 1px solid #e2e2e3 !important;
    border-radius: 7px !important;
    background: #ffffff !important;
    color: #343537 !important;
}
.config-row label:has(input:checked) {border-color: #202123 !important; background: #f3f3f4 !important;}
.config-row input {accent-color: #202123 !important;}
.privacy-note {border: 0; border-radius: 8px; background: #f7f7f8 !important; color: #6e7073 !important;}
.privacy-note b {color: #343537 !important;}
.launch-panel {max-width: none; margin: 12px 0 0 !important; padding: 12px !important; border-radius: 10px !important;}
.launch-copy {display: none !important;}
#run-button {width: 100%; background: #202123 !important; color: #fff !important;}
.calibration-status, .court-preview {background: #fafafa !important;}
.manual-calibration {background: #fafafa !important;}
.pipeline-progress-card {color: #202123 !important;}
.pipeline-progress-heading strong, .progress-percent, .pipeline-progress-detail b {color: #202123 !important;}
.stage-log {padding: 16px !important;}
.results-tabs {max-width: none;}
.gradio-container button.primary {background: #202123 !important; border-color: #202123 !important; color: #fff !important;}
.gradio-container button.secondary {background: #fff !important; border-color: #dedee0 !important; color: #202123 !important;}
footer {display: none !important;}
@media (max-width: 820px) {
    .gradio-container {padding: 0 12px 30px !important;}
    .native-sidebar {position: static !important; width: 100% !important; min-width: 0 !important; padding: 12px !important; border-right: 0 !important; border-bottom: 1px solid #e8e8e9 !important;}
    .native-sidebar::before {display: none;}
    .workflow-page {height: auto; min-height: 0; padding-top: 24px !important;}
}

"""

INITIAL_WEBUI_CSS = WEBUI_CSS.split(
    "/* Codex-inspired workspace shell: quiet canvas, fixed navigation, focused content. */",
    1,
)[0]
