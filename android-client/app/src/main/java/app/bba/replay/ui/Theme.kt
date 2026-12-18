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
    onSecondary = Color(0xFF192E24),
    tertiary = Color(0xFFEFB388),
    onTertiary = Color(0xFF382317),
    tertiaryContainer = Color(0xFF463224),
    onTertiaryContainer = Color(0xFFFFD7B7),
    secondaryContainer = Color(0xFF283C34),
    onSecondaryContainer = Color(0xFFDBE8DE),
    background = Color(0xFF0D1613),
    onBackground = Color(0xFFEDF7F0),
    surface = Color(0xFF111F1A),
    surfaceTint = Color(0xFF83AE8B),
    surfaceVariant = Color(0xFF20362B),
    surfaceContainerLowest = Color(0xFF0C1712),
    surfaceContainerLow = Color(0xFF152720),
    surfaceContainer = Color(0xFF1A2B24),
    surfaceContainerHigh = Color(0xFF22362D),
    surfaceContainerHighest = Color(0xFF2B4134),
    onSurface = Color(0xFFEDF7F0),
    onSurfaceVariant = Muted,
    outline = Color(0xFF708D7E),
    outlineVariant = Color(0xFF344D41),
    error = Color(0xFFFFBAA6),
    onError = Color(0xFF401D16),
    errorContainer = Color(0xFF4B2A22),
    onErrorContainer = Color(0xFFFFDAD0),
)

@Composable
fun BbaTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = colors, content = content)
}
