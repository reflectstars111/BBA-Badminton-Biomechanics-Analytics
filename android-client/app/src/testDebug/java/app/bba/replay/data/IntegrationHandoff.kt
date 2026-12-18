package app.bba.replay.data

import java.io.File
import java.util.zip.ZipFile
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl

internal class Account(val alias: String, val username: String, val password: String, val taskId: String)
internal class Handoff(val base: HttpUrl, val accounts: List<Account>)

internal fun readHandoff(credentials: File, zip: ZipFile): Handoff {
    val text = credentials.readText()
    val base = Regex("""https://[A-Za-z0-9.-]+(?::[0-9]+)?/api/v1/""")
        .find(text)?.value?.toHttpUrl() ?: error("Missing base")
    val script = entry(zip, "check_api.py")
    val rows = text.lineSequence().filter { it.startsWith("|") }.drop(2).map {
        it.trim('|').split('|').map { cell -> cell.trim().trim('`') }
    }.toList()
    check(rows.size == 2 && rows.all { it.size == 2 })
    val accounts = rows.mapIndexed { index, fields ->
        val username = fields[0]
        val id = Regex("""["']${Regex.escape(username)}["']\s*:\s*["']([^"']+)["']""")
            .find(script)?.groupValues?.get(1) ?: error("Missing account mapping")
        Account(if (index == 0) "A" else "B", username, fields[1], id)
    }
    check(script.contains("${base.scheme}://${base.host}") && accounts.map { it.taskId }.distinct().size == 2)
    return Handoff(base, accounts)
}

internal fun entry(zip: ZipFile, name: String): String =
    zip.getInputStream(requireNotNull(zip.getEntry(name))).bufferedReader().use { it.readText() }

internal inline fun <reified T> parse(zip: ZipFile, name: String): T =
    requireNotNull(moshi.adapter(T::class.java).fromJson(entry(zip, "A-真实任务/$name.json")))

internal fun safeFailure(problem: Exception): String =
    if (problem is ApiFailure) "HTTP ${problem.status}" else problem.javaClass.simpleName
