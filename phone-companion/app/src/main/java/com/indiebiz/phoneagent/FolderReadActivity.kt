package com.indiebiz.phoneagent

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Bundle
import android.provider.DocumentsContract
import android.widget.Toast

/** Let Android own the folder choice and the durable grant. */
class FolderReadActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return
        val picker = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
            putExtra(DocumentsContract.EXTRA_INITIAL_URI, DocumentsContract.buildDocumentUri(
                "com.android.externalstorage.documents", "primary:Download"
            ))
        }
        try {
            startActivityForResult(picker, PICK_FOLDER)
        } catch (_: ActivityNotFoundException) {
            done("시스템 폴더 선택기를 열 수 없습니다.")
        }
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != PICK_FOLDER) return
        if (resultCode != RESULT_OK) {
            finish()
            return
        }
        val uri = data?.data
        val read = Intent.FLAG_GRANT_READ_URI_PERMISSION
        if (uri == null || !DocumentsContract.isTreeUri(uri) || (data.flags and read) == 0) {
            done("선택한 폴더의 읽기 권한을 받지 못했습니다.")
            return
        }
        try {
            contentResolver.takePersistableUriPermission(uri, read)
            val saved = contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission }
            done(if (saved) "폴더 읽기 권한을 저장했습니다." else "폴더 읽기 권한이 저장되지 않았습니다.")
        } catch (_: SecurityException) {
            done("폴더 읽기 권한을 저장할 수 없습니다.")
        }
    }

    private fun done(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
        finish()
    }

    private companion object { const val PICK_FOLDER = 1 }
}
