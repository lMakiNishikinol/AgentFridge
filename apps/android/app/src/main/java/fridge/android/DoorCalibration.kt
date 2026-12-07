package fridge.android

import android.content.Context
import fridge.edge.PassageTracker

internal data class DoorCalibration(val top: Float, val bottom: Float, val invert: Boolean) {
    init {
        require(top > 0f && top < bottom && bottom < 1f)
    }

    fun zone(position: Float): PassageTracker.Zone {
        val normalized = if (invert) 1f - position else position
        return when {
            normalized < top -> PassageTracker.Zone.OUTSIDE
            normalized > bottom -> PassageTracker.Zone.INSIDE
            else -> PassageTracker.Zone.GATE
        }
    }

    fun save(context: Context) {
        check(context.getSharedPreferences("door-calibration", Context.MODE_PRIVATE).edit()
            .putFloat("top", top).putFloat("bottom", bottom).putBoolean("invert", invert).commit())
    }

    companion object {
        fun load(context: Context): DoorCalibration {
            val values = context.getSharedPreferences("door-calibration", Context.MODE_PRIVATE)
            return DoorCalibration(values.getFloat("top", 0.23f), values.getFloat("bottom", 0.37f),
                values.getBoolean("invert", true))
        }
    }
}
