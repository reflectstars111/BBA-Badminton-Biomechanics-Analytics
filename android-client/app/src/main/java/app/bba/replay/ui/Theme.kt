package app.bba.replay.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.RowScope
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

internal val CourtGreen = Color(0xFF006B51)
internal val HomeMint = Color(0xFFDAF3E5)
internal val Muted = Color(0xFF536863)
internal val FarColor = Color(0xFF285CB8)
internal val ColorPressure = Color(0xFF985011)
internal val VideoHighlight = Color(0xFFDAFB84)
private val Ink = Color(0xFF142E29)
private val PageBackground = Color(0xFFF4F8F6)
private val SelectionMint = Color(0xFFDFF4E9)
private val AttentionApricot = Color(0xFFFFF0DE)

private val colors = lightColorScheme(
    primary = CourtGreen,
    onPrimary = Color.White,
    primaryContainer = SelectionMint,
    onPrimaryContainer = CourtGreen,
    secondary = Color(0xFF43675B),
    onSecondary = Color.White,
    secondaryContainer = SelectionMint,
    onSecondaryContainer = Ink,
    tertiary = ColorPressure,
    onTertiary = Color.White,
    tertiaryContainer = AttentionApricot,
    onTertiaryContainer = ColorPressure,
    background = PageBackground,
    onBackground = Ink,
    surface = Color.White,
    surfaceTint = CourtGreen,
    surfaceVariant = Color(0xFFE9EFED),
    surfaceBright = Color.White,
    surfaceDim = Color(0xFFE0EAE4),
    surfaceContainerLowest = Color.White,
    surfaceContainerLow = Color.White,
    surfaceContainer = Color.White,
    surfaceContainerHigh = Color.White,
    surfaceContainerHighest = Color(0xFFE0EAE4),
    onSurface = Ink,
    onSurfaceVariant = Muted,
    outline = Color(0xFF70857C),
    outlineVariant = Color(0xFFDAE6E0),
    error = Color(0xFFB3261E),
    onError = Color.White,
    errorContainer = Color(0xFFFCE8E6),
    onErrorContainer = Color(0xFF7B1B18),
    inverseSurface = Color(0xFF263D34),
    inverseOnSurface = PageBackground,
    inversePrimary = Color(0xFF9CE2C3),
    scrim = Color.Black,
    primaryFixed = SelectionMint,
    primaryFixedDim = Color(0xFF9CE2C3),
    onPrimaryFixed = Ink,
    onPrimaryFixedVariant = CourtGreen,
    secondaryFixed = SelectionMint,
    secondaryFixedDim = Color(0xFFB2CCBD),
    onSecondaryFixed = Ink,
    onSecondaryFixedVariant = Color(0xFF43675B),
    tertiaryFixed = AttentionApricot,
    tertiaryFixedDim = Color(0xFFF5CB9E),
    onTertiaryFixed = Color(0xFF5E360B),
    onTertiaryFixedVariant = ColorPressure,
)

@Composable
fun BbaTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = colors, content = content)
}

@Composable
internal fun BbaOutlinedButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    contentPadding: PaddingValues = ButtonDefaults.ContentPadding,
    content: @Composable RowScope.() -> Unit,
) {
    OutlinedButton(
        onClick = onClick,
        modifier = modifier,
        enabled = enabled,
        colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.primary),
        border = if (enabled) BorderStroke(1.dp, MaterialTheme.colorScheme.outline)
            else ButtonDefaults.outlinedButtonBorder(enabled = false),
        contentPadding = contentPadding,
        content = content,
    )
}
