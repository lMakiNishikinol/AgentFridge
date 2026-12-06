package fridge.android

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.security.MessageDigest

/** Stores a verified live event and its single crop in the same durable row. */
class EventOutbox(context: Context) : SQLiteOpenHelper(
    context.applicationContext, "edge-outbox.db", null, 1,
) {
    data class Pending(val id: String, val metadata: String, val jpeg: ByteArray, val attempts: Int)

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE events (
                id TEXT PRIMARY KEY,
                metadata TEXT NOT NULL,
                jpeg BLOB,
                digest TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                ready_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                acknowledged INTEGER NOT NULL DEFAULT 0
            )""".trimIndent()
        )
        db.execSQL("CREATE TABLE delivery_state (id INTEGER PRIMARY KEY, paused INTEGER NOT NULL)")
        db.execSQL("INSERT INTO delivery_state VALUES (1, 0)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        error("No outbox migration from $oldVersion to $newVersion")
    }

    fun enqueue(id: String, metadata: String, jpeg: ByteArray, now: Long) {
        require(id.isNotBlank() && metadata.isNotBlank())
        require(jpeg.size in 1..2_000_000)
        val digest = MessageDigest.getInstance("SHA-256").digest(jpeg)
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.rawQuery("SELECT metadata, digest FROM events WHERE id = ?", arrayOf(id)).use { existing ->
                if (existing.moveToFirst()) {
                    check(existing.getString(0) == metadata && existing.getString(1) == digest) {
                        "Event identity already belongs to a different capture"
                    }
                    db.setTransactionSuccessful()
                    return
                }
            }
            check(pendingCount(db) < 128) { "Event outbox capacity reached" }
            db.insertOrThrow("events", null, ContentValues().apply {
                put("id", id)
                put("metadata", metadata)
                put("jpeg", jpeg)
                put("digest", digest)
                put("created_at", now)
                put("ready_at", now)
            })
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    /** A single delivery loop reads the next due event, keeping the same ID on retries. */
    fun next(now: Long): Pending? = readableDatabase.rawQuery(
        """SELECT id, metadata, jpeg, attempts FROM events
           WHERE acknowledged = 0 AND ready_at <= ?
           AND (SELECT paused FROM delivery_state WHERE id = 1) = 0
           ORDER BY ready_at, created_at, id LIMIT 1""".trimIndent(),
        arrayOf(now.toString()),
    ).use { row ->
        if (row.moveToFirst()) Pending(row.getString(0), row.getString(1), row.getBlob(2), row.getInt(3))
        else null
    }

    fun defer(item: Pending, now: Long) {
        val delay = (1_000L shl item.attempts.coerceAtMost(8)).coerceAtMost(120_000)
        writableDatabase.update("events", ContentValues().apply {
            put("attempts", item.attempts + 1)
            put("ready_at", now + delay)
        }, "id = ? AND acknowledged = 0 AND attempts = ?", arrayOf(item.id, item.attempts.toString()))
    }

    fun setAuthorizationPaused(paused: Boolean) {
        writableDatabase.execSQL(
            "UPDATE delivery_state SET paused = ? WHERE id = 1", arrayOf(if (paused) 1 else 0),
        )
    }

    fun authorizationPaused(): Boolean =
        readableDatabase.rawQuery("SELECT paused FROM delivery_state WHERE id = 1", null).use {
            check(it.moveToFirst())
            it.getInt(0) != 0
        }

    /** Call after validating that the durable W04 receipt identifies this event. */
    fun acknowledge(id: String, receiptEventId: String) {
        require(id == receiptEventId)
        writableDatabase.update("events", ContentValues().apply {
            put("acknowledged", 1)
            putNull("jpeg")
        }, "id = ? AND acknowledged = 0", arrayOf(id))
    }

    fun pendingCount(): Int = pendingCount(readableDatabase)

    private fun pendingCount(db: SQLiteDatabase): Int =
        db.rawQuery("SELECT COUNT(*) FROM events WHERE acknowledged = 0", null).use { cursor ->
            check(cursor.moveToFirst())
            cursor.getInt(0)
        }
}
