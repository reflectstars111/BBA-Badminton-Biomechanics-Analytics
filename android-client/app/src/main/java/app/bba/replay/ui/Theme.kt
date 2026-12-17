package app.bba.replay.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

internal val CourtGreen = Color(0xFF14342A)
internal val Lime = Color(0xFFDAFB84)
internal val Muted = Color(0xFFB2C7BB)

private val colors = darkColorScheme(
    primary = Lime,
    onPrimary = Color(0xFF18240C),
    primaryContainer = Color(0xFF304A23),
    onPrimaryContainer = Lime,
    secondary = Muted,
    secondaryContainer = Color(0xFF283C34),
    onSecondaryContainer = Color(0xFFDBE8DE),
    background = Color(0xFF0D1613),
    onBackground = Color(0xFFEDF7F0),
    surface = Color(0xFF111F1A),
    surfaceContainer = Color(0xFF1A2B24),
    surfaceContainerHigh = Color(0xFF22362D),
    onSurface = Color(0xFFEDF7F0),
    onSurfaceVariant = Muted,
    outline = Color(0xFF708D7E),
    outlineVariant = Color(0xFF344D41),
    error = Color(0xFFFFBAA6),
)

@Composable
fun BbaTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = colors, content = content)
}
