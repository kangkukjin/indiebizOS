"""Read documents inside folders selected in the Android launcher."""
import os

from java import jclass

from indiebiz_android import context

Documents = jclass("android.provider.DocumentsContract")
Uri = jclass("android.net.Uri")


def readable_folders():
    resolver = context.getContentResolver()
    return [str(grant.getUri()) for grant in resolver.getPersistedUriPermissions().toArray()
            if grant.isReadPermission() and Documents.isTreeUri(grant.getUri())]


def folder_documents(folder):
    """List the immediate children with their original display names and document IDs."""
    if folder not in readable_folders():
        raise PermissionError("폴더 읽기 승인이 필요합니다.")
    tree = Uri.parse(folder)
    children = Documents.buildChildDocumentsUriUsingTree(tree, Documents.getTreeDocumentId(tree))
    cursor = context.getContentResolver().query(
        children, ["document_id", "_display_name", "mime_type"], None, None, None)
    if cursor is None:
        raise OSError("폴더 목록을 열 수 없습니다.")
    try:
        rows = []
        while cursor.moveToNext():
            rows.append({"id": str(cursor.getString(0)), "name": str(cursor.getString(1)),
                         "mime": str(cursor.getString(2))})
        if cursor.getExtras().getBoolean(Documents.EXTRA_LOADING, False):
            raise OSError("폴더 목록을 불러오는 중입니다.")
        return rows
    finally:
        cursor.close()


def open_document(folder, document_id):
    """Return a binary stream. Android enforces membership in the granted tree."""
    if folder not in readable_folders():
        raise PermissionError("폴더 읽기 승인이 필요합니다.")
    uri = Documents.buildDocumentUriUsingTree(Uri.parse(folder), document_id)
    descriptor = context.getContentResolver().openFileDescriptor(uri, "r")
    if descriptor is None:
        raise OSError("문서를 열 수 없습니다.")
    return os.fdopen(descriptor.detachFd(), "rb")
