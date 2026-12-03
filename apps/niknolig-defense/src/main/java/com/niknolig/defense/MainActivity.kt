package com.niknolig.defense

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.TextView
import android.widget.Toast

class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        findViewById<Button>(R.id.support_contact_button).setOnClickListener {
            startActivity(Intent(this, SupportActivity::class.java))
        }

        findViewById<Button>(R.id.learning_profile_button).setOnClickListener {
            startActivity(Intent(this, LearningProfileActivity::class.java))
        }

        findViewById<Button>(R.id.assistant_button).setOnClickListener {
            startActivity(Intent(this, AssistantActivity::class.java))
        }

        findViewById<Button>(R.id.security_dashboard_button).setOnClickListener {
            startActivity(Intent(this, SecurityDashboardActivity::class.java))
        }

        findViewById<Button>(R.id.device_link_button).setOnClickListener {
            startActivity(Intent(this, DeviceLinkActivity::class.java))
        }

        findViewById<Button>(R.id.defense_access_button).setOnClickListener {
            startActivity(Intent(this, EntitlementActivity::class.java))
        }

        findViewById<Button>(R.id.sign_out_button).setOnClickListener {
            AccountSession.set(null)
            it.visibility = View.GONE
            Toast.makeText(this, R.string.account_signed_out, Toast.LENGTH_SHORT).show()
            refreshStatus()
        }
    }

    override fun onResume() {
        super.onResume()
        refreshStatus()
    }

    private fun refreshStatus() {
        findViewById<Button>(R.id.sign_out_button).visibility =
            if (AccountSession.token() != null) View.VISIBLE else View.GONE
        Thread({
            val state = SystemState.probe(applicationContext)
            val diagnosis = DeviceLinkProfile.statusReport(applicationContext)?.second
            runOnUiThread {
                if (isFinishing) return@runOnUiThread
                findViewById<TextView>(R.id.system_status_text).text = state.headline(this)
                findViewById<TextView>(R.id.device_status_text).text =
                    listOfNotNull(state.statusText(this), diagnosis).joinToString("\n")
            }
        }, "main-status").start()
    }
}
