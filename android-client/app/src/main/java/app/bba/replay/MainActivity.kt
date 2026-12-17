package app.bba.replay

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import app.bba.replay.ui.BbaTheme
import app.bba.replay.ui.AppNavigation

class MainActivity : ComponentActivity() {
    private val environment by lazy { buildEnvironment() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            BbaTheme { AppNavigation(environment, this) }
        }
    }
}
