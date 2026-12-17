package com.indiebiz.phoneagent

import android.content.Context
import android.util.Log
import java.io.File
import java.util.zip.ZipInputStream

/**
 * 정본 IBL 엔진 트리(indiebiz_base.zip 에셋)를 filesDir 로 풀어 실제 파일 트리를 만든다.
 * tool_loader 가 iterdir/exists/파일경로 동적로드를 쓰므로 물리적 파일이 필요하다.
 * 반환 경로를 phone_api.serve 에 넘겨 INDIEBIZ_BASE_PATH 로 쓴다.
 *
 * 앱 열 때마다 자동 시작되므로 버전(=설치 시각) 마커로 재추출을 스킵 — 이미 현재 APK 의
 * 트리가 풀려 있으면 그대로 쓴다. 재설치(개발 갱신) 시에만 재추출.
 */
object BaseBundle {
    private const val ASSET = "indiebiz_base.zip"
    private const val DIR = "indiebiz_base"

    /**
     * 링크를 따라가지 않고 지운다. File.deleteRecursively 는 폴더 링크를 따라 들어가 대상의 내용을
     * 지운다 — 부팅이 filesDir/secrets 를 가리키게 놓은 링크 때문에 Gmail 토큰이 지워졌다(2026-12-10).
     */
    private fun deleteTree(f: File) {
        if (java.nio.file.Files.isDirectory(f.toPath(), java.nio.file.LinkOption.NOFOLLOW_LINKS)) {
            f.listFiles()?.forEach { deleteTree(it) }
        }
        f.delete()
    }

    fun ensure(ctx: Context): String {
        val target = File(ctx.filesDir, DIR)
        val marker = File(target, ".version")
        val version = try {
            ctx.packageManager.getPackageInfo(ctx.packageName, 0).lastUpdateTime.toString()
        } catch (_: Throwable) { "0" }

        // 같은 APK 의 트리가 이미 풀려 있으면 재추출 스킵(빠른 자동시작).
        if (target.exists() && marker.exists() && marker.readText().trim() == version) {
            return target.absolutePath
        }

        // 엔진에 남은 이전 버전의 색인·폴더 메모·음악 재생목록을 삭제 전에 보존한다.
        for (relative in listOf("packages/storage_scans", "music")) {
            val old = File(target, "data/$relative")
            if (old.isDirectory && !java.nio.file.Files.isSymbolicLink(old.toPath())) {
                val saved = File(ctx.filesDir, "userdata/${old.name}")
                saved.parentFile?.mkdirs()
                check(!saved.exists() && old.renameTo(saved)) { "기존 사용자 데이터를 보존할 수 없습니다. $relative" }
            }
        }
        if (target.exists()) deleteTree(target)
        target.mkdirs()
        val canonicalRoot = target.canonicalPath + File.separator

        ctx.assets.open(ASSET).use { ins ->
            ZipInputStream(ins.buffered()).use { zis ->
                var entry = zis.nextEntry
                while (entry != null) {
                    val out = File(target, entry.name)
                    // zip-slip 방어(우리 빌드 산출이지만 안전벨트)
                    if (!out.canonicalPath.startsWith(canonicalRoot)) {
                        throw SecurityException("zip 항목 경로 이탈: ${entry.name}")
                    }
                    if (entry.isDirectory) {
                        out.mkdirs()
                    } else {
                        out.parentFile?.mkdirs()
                        out.outputStream().use { zis.copyTo(it) }
                    }
                    entry = zis.nextEntry
                }
            }
        }
        marker.writeText(version)
        Log.i("BaseBundle", "엔진 트리 추출 완료(v=$version) → ${target.absolutePath}")
        return target.absolutePath
    }
}
