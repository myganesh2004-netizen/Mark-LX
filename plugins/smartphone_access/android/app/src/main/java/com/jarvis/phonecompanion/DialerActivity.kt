package com.jarvis.phonecompanion

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.telecom.TelecomManager
import android.text.InputType
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.GridLayout
import android.widget.LinearLayout
import android.widget.TextView

/** Small ACTION_DIAL screen required for the user-approved default phone role. */
class DialerActivity : Activity() {
    private lateinit var number: EditText
    private var pendingCall = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = android.graphics.Color.rgb(9, 6, 5)
        window.navigationBarColor = android.graphics.Color.rgb(9, 6, 5)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(28), dp(24), dp(20))
            setBackgroundColor(android.graphics.Color.rgb(9, 6, 5))
        }
        root.addView(TextView(this).apply {
            text = "JARVIS PHONE"; textSize = 18f; letterSpacing = .12f
            setTextColor(android.graphics.Color.rgb(255, 178, 63)); gravity = Gravity.CENTER
        }, LinearLayout.LayoutParams(-1, dp(52)))
        number = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_PHONE
            setSingleLine(true)
            textSize = 24f; gravity = Gravity.CENTER
            setTextColor(android.graphics.Color.WHITE); setHintTextColor(android.graphics.Color.GRAY)
            hint = "Phone number"
            setText(intent?.data?.schemeSpecificPart.orEmpty())
        }
        root.addView(number, LinearLayout.LayoutParams(-1, dp(64)))
        val grid = GridLayout(this).apply { columnCount = 3; rowCount = 4 }
        listOf("1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#").forEach { digit ->
            val button = keypadButton(digit) { number.append(digit) }
            grid.addView(button, GridLayout.LayoutParams().apply {
                width = 0; height = dp(62); columnSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f)
                rowSpec = GridLayout.spec(GridLayout.UNDEFINED, 1f); setMargins(dp(4), dp(4), dp(4), dp(4))
            })
        }
        root.addView(grid, LinearLayout.LayoutParams(-1, dp(280)))
        val controls = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        controls.addView(keypadButton("⌫") {
            val text = number.text
            if (text.isNotEmpty()) text.delete(text.length - 1, text.length)
        }, LinearLayout.LayoutParams(0, dp(54), 1f).apply { rightMargin = dp(8) })
        controls.addView(Button(this).apply {
            text = "CALL"; textSize = 15f; setTextColor(android.graphics.Color.BLACK)
            setBackgroundColor(android.graphics.Color.rgb(255, 178, 63)); setOnClickListener { placeCall() }
        }, LinearLayout.LayoutParams(0, dp(54), 2f).apply { leftMargin = dp(8) })
        root.addView(controls, LinearLayout.LayoutParams(-1, dp(64)))
        root.addView(Button(this).apply { text = "CLOSE"; setOnClickListener { finish() } })
        setContentView(root)
    }

    private fun placeCall() {
        val dial = number.text.toString().trim()
        if (dial.isBlank()) { number.error = "Enter a phone number"; return }
        if (checkSelfPermission(Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            pendingCall = true
            requestPermissions(arrayOf(Manifest.permission.CALL_PHONE), 71)
            return
        }
        try {
            val telecom = getSystemService(TELECOM_SERVICE) as TelecomManager
            telecom.placeCall(Uri.fromParts("tel", dial, null), Bundle())
            finish()
        } catch (e: Exception) { number.error = e.message ?: "Call could not be placed" }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 71 && grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED && pendingCall) {
            pendingCall = false; placeCall()
        }
    }

    private fun keypadButton(label: String, action: () -> Unit) = Button(this).apply {
        text = label; textSize = 21f; setTextColor(android.graphics.Color.rgb(255, 220, 177))
        setBackgroundColor(android.graphics.Color.rgb(31, 20, 11)); setOnClickListener { action() }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
}
