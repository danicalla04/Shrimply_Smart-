    /*
    * ================================================================
    * WeMos D1 R1 â€” Receiver + Feeder + LEDs + Buzzer (NO Sensor Shield)
    * = wemos_receiver_no_shield2 (Arduino sensors â†’ sensor_api.php)
    * + wemos_feeder (HC-SR04 + continuous servo)
    * ================================================================
    * Board: LOLIN(WEMOS) D1 R1  â† select in Arduino IDE
    *
    * ----------------------------------------------------------------
    * PINS (no conflicts)
    *   SoftSerial (Arduino):  D5 RX â† Uno D10 (1k/2k divider)
    *                          D6 TX â†’ Uno D11
    *   HC-SR04:               D3 Trig | D4 Echo
    *   Servo:                 D7 SIG  (external 5â€“6V + common GND)
    *   USB Serial:            hardware RX/TX only (115200)
    *   LED1:                  D9 (GPIO2, active HIGH)
    *   LED2:                  D2 (GPIO16, active HIGH)
    *   LED3:                  D8 (GPIO0, active HIGH)
    *   Buzzer driver:         D10 (GPIO15, active HIGH)
    *
    * ----------------------------------------------------------------
    * EXTERNAL 5V SUPPLY â†’ WEMOS D1 R1 (required for servo + sensors)
    * Use a 5V wall adapter / power bank / buck converter (â‰¥2A).
    * Do NOT power the servo from USB / WeMos 5V pin alone.
    *
    *   Adapter RED  (+5V)  â†’ WeMos  5V pin   (the 5V pin, NEVER 3.3V)
    *   Adapter BLACK (GND) â†’ WeMos  GND pin
    *
    * Then share that SAME 5V and GND with the feeder parts:
    *
    *   +5V rail (all RED together):
    *     Adapter +5V â”€â”€â”¬â”€â”€ WeMos 5V
    *                   â”œâ”€â”€ Servo RED
    *                   â””â”€â”€ HC-SR04 VCC
    *
    *   GND rail (all BLACK / BROWN together) â€” required:
    *     Adapter GND â”€â”€â”¬â”€â”€ WeMos GND
    *                   â”œâ”€â”€ Servo BROWN
    *                   â”œâ”€â”€ HC-SR04 GND
    *                   â””â”€â”€ Arduino GND  (SoftSerial common ground)
    *
    *   Signal only (no power):
    *     Servo YELLOW  â†’ WeMos D7
    *     HC-SR04 Trig  â†’ WeMos D3
    *     HC-SR04 Echo  â†’ WeMos D4  (Echo is 5V: use 1k/2k divider)
    *
    *
    * USB WHILE POWERED:
    *   OK to plug USB for Serial Monitor IF adapter GND is already common.
    *   If the board resets or gets hot: unplug USB and use only the 5V adapter,
    *   or unplug the adapter 5V wire and use USB only for code upload.
    *
    * NEVER:
    *   - Put 5V on the 3.3V pin (kills ESP8266)
    *   - Skip common GND (servo/ultrasonic will glitch, HTTP -1, random resets)
    *   - Feed VIN with 5V AND 5V pin at the same time from two supplies
    *
    * Serial servo commands (USB monitor, Newline):
    *   L / L45      â†’ same as Feeding Servo ON  (spin ~45Â° left)
    *   R / R45      â†’ same as Feeding Servo OFF (spin ~45Â° right)
    *   L90 / R90    â†’ custom degrees (1â€“180)
    *   0            â†’ force STOP / OFF
    *
    * HOW IT WORKS:
    *   1. Arduino SoftSerial every ~5s â†’ POST sensor_api.php
    *   2. Ultrasonic every 60s â†’ Serial + POST Django live feeder API (website)
    *   3. Website Servo ON â†’ spin LEFT (L); Servo OFF â†’ spin RIGHT (R)
    *      (WeMos polls servo_cmd_api.php)
    *   4. USB Serial still accepts: L / R / L90 / R45 / 1â€“180 / 0
    * ================================================================
    */

    #include <ESP8266WiFi.h>
    #include <ESP8266HTTPClient.h>
    #include <WiFiClient.h>
    #include <SoftwareSerial.h>
    #include <Servo.h>

    // â”€â”€ Wi-Fi Credentials â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    const char* WIFI_SSID     = "CHANGE_ME";
    const char* WIFI_PASSWORD = "CHANGE_ME";

    // â”€â”€ Server / Database Endpoint (live Hostinger VPS) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    // Public site: http://187.77.139.246  (use shrimplysmart.online later when DNS works)
    // WeMos Wi-Fi must have internet (phone hotspot â†’ mobile data ON).
    // Use http:// not https:// â€” ESP8266 HTTPClient here is HTTP-only.
    const char* SERVER_URL    = "http://187.77.139.246/sensor_api.php";
    const char* FEEDER_URL    = "http://187.77.139.246/api/update-feeder-telemetry/";
    const char* SERVO_CMD_URL = "http://187.77.139.246/servo_cmd_api.php";
    const char* OUTPUT_CMD_URL = "http://187.77.139.246/api/hardware/commands/poll/";
    const char* STATUS_URL = "http://187.77.139.246/api/hardware/status/";
    const char* OUTPUT_REPORT_URL = "http://187.77.139.246/api/hardware/outputs/";

    // â”€â”€ SoftSerial (Arduino â†” WeMos) â€” D5 / D6 â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    #define SW_RX_PIN D5
    #define SW_TX_PIN D6
    SoftwareSerial arduinoSerial(SW_RX_PIN, SW_TX_PIN);
    #define ARDUINO_BAUD 9600

    // â”€â”€ Feeder: ultrasonic + servo â€” D3 / D4 / D7 â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    #define TRIG_PIN  D3
    #define ECHO_PIN  D4
    #define SERVO_PIN D7

    // On D1 R1, D11 aliases D7 (servo) and D12 aliases D6 (Arduino TX).
    // Rewire those two LEDs to D2 and D8. These LEDs are wired active HIGH.
    #define LED1_PIN D9  // BLUE: everything normal
    #define LED2_PIN D2  // YELLOW: one or more warnings
    #define LED3_PIN D8  // RED: disconnected device or four bad sensors
    // GPIO15 must stay LOW at boot. Drive a passive buzzer through an NPN transistor.
    #define BUZZER_PIN D10

    const int STOP_US = 1500;
    const int SPIN_LEFT_US  = 1000;   // L / website Servo ON
    const int SPIN_RIGHT_US = 2000;   // R / website Servo OFF
    const int SPIN_DEGREES = 45;      // website + Serial L/R â†’ L45 / R45
    const float MS_PER_DEGREE = 10;   // 160Â° â†’ 1600 ms. Raise if rotation is short.
    const unsigned long DISTANCE_INTERVAL_MS = 60000;
    const unsigned long SERVO_CMD_POLL_MS = 1500;
    const unsigned long OUTPUT_CMD_POLL_MS = 1500;
    const unsigned long STATUS_POLL_MS = 5000;
    const unsigned long MANUAL_TEST_MS = 30000;
    const unsigned long STATUS_TIMEOUT_MS = 20000;

    String receivedLine = "";
    String usbSerialBuffer = "";
    unsigned long lastWifiAttempt = 0;
    unsigned long lastDistanceMs = 0;
    unsigned long lastServoCmdPollMs = 0;
    unsigned long lastOutputCmdPollMs = 0;
    unsigned long lastStatusPollMs = 0;
    unsigned long lastStatusSuccessMs = 0;
    unsigned long manualOverrideUntilMs = 0;
    bool statusReceived = false;
    bool servoBusy = false;
    String lastMotorState = "OFF";
    long lastWebServoCmdId = 0;
    long lastWebOutputCmdId = 0;
    bool outputCmdSynced = false;
    bool buzzerOn = false;
    bool pendingLeft = false;
    bool pendingRight = false;

    Servo feederServo;

    // â”€â”€ Wi-Fi â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    void connectWiFi() {
      if (WiFi.status() == WL_CONNECTED) return;

      Serial.print("[WiFi] Connecting to \"");
      Serial.print(WIFI_SSID);
      Serial.print("\"");
      WiFi.mode(WIFI_STA);
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

      int tries = 0;
      while (WiFi.status() != WL_CONNECTED && tries < 20) {
        delay(500);
        Serial.print(".");
        tries++;
      }

      if (WiFi.status() == WL_CONNECTED) {
        Serial.println("\n[WiFi] Connected!");
        Serial.print("[WiFi] IP Address: ");
        Serial.println(WiFi.localIP());
      } else {
        Serial.println("\n[WiFi] FAILED â€” will retry later. Sensor display still works.");
      }
      lastWifiAttempt = millis();
    }

    // â”€â”€ Feeder helpers (from wemos_feeder) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    float readDistanceCm() {
      digitalWrite(TRIG_PIN, LOW);
      delayMicroseconds(2);
      digitalWrite(TRIG_PIN, HIGH);
      delayMicroseconds(10);
      digitalWrite(TRIG_PIN, LOW);

      unsigned long duration = pulseIn(ECHO_PIN, HIGH, 30000UL);
      if (duration == 0) return -1.0;

      float cm = duration * 0.0343 / 2.0;
      if (cm < 2.0 || cm > 400.0) return -1.0;
      return cm;
    }

    void sendFeederTelemetry(float cm) {
      if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[FEEDER] WiFi down â€” skip website upload.");
        return;
      }

      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      http.begin(client, FEEDER_URL);
      http.addHeader("Content-Type", "application/x-www-form-urlencoded");

      String postBody = "device_id=wemos-feeder&motor_state=" + lastMotorState;
      if (cm >= 0) {
        postBody += "&distance_cm=";
        postBody += String(cm, 1);
      }

      int httpCode = http.POST(postBody);
      Serial.print("[FEEDER] HTTP ");
      Serial.println(httpCode);
      if (httpCode > 0) {
        Serial.print("[FEEDER] ");
        Serial.println(http.getString());
      }
      http.end();
    }

    void printDistance() {
      float cm = readDistanceCm();
      Serial.println("---- Ultrasonic ----");
      if (cm < 0) {
        Serial.println("Distance: out of range / no echo");
      } else {
        Serial.print("Distance: ");
        Serial.print(cm, 1);
        Serial.println(" cm");
      }
      Serial.println("--------------------");
      sendFeederTelemetry(cm);
    }

    void servoOff() {
      feederServo.detach();
      pinMode(SERVO_PIN, OUTPUT);
      digitalWrite(SERVO_PIN, LOW);
    }

    void servoHardStop() {
      // Cut the PWM immediately. Holding 1500 us after a spin makes
      // continuous servos creep another ~30Â° because 1500 is rarely true-stop.
      servoOff();
      lastMotorState = "OFF";
      Serial.println("Servo STOP / OFF");
    }

    void setLed(uint8_t pin, bool on) {
      digitalWrite(pin, on ? HIGH : LOW);
    }

    void setBuzzer(bool on) {
      if (buzzerOn == on) return;
      buzzerOn = on;
      if (on) tone(BUZZER_PIN, 2500);
      else noTone(BUZZER_PIN);
    }

    String outputField(const String& body, const String& key);

    bool applyOutputCommand(String target, bool on) {
      target.toUpperCase();
      if (target != "LED1" && target != "LED2" && target != "LED3" &&
          target != "BUZZER" && target != "ALL") return false;
      // Keep only one color lit, including during manual LED tests.
      if (on && (target == "LED1" || target == "LED2" || target == "LED3" || target == "ALL")) {
        setLed(LED1_PIN, false);
        setLed(LED2_PIN, false);
        setLed(LED3_PIN, false);
      }
      if (target == "LED1" || target == "ALL") setLed(LED1_PIN, on);
      if (target == "LED2") setLed(LED2_PIN, on);
      if (target == "LED3") setLed(LED3_PIN, on);
      if (target == "BUZZER" || target == "ALL") setBuzzer(on);
      manualOverrideUntilMs = millis() + MANUAL_TEST_MS;
      Serial.print("[Output] ");
      Serial.print(target);
      Serial.println(on ? " ON" : " OFF");
      return true;
    }

    void applyAutomaticStatus(const String& color, bool buzzer) {
      setLed(LED1_PIN, color == "BLUE");
      setLed(LED2_PIN, color == "YELLOW");
      setLed(LED3_PIN, color == "RED");
      setBuzzer(buzzer);
    }

    void reportOutputState() {
      if (WiFi.status() != WL_CONNECTED) return;
      String color = digitalRead(LED1_PIN) == HIGH ? "BLUE" :
                    digitalRead(LED2_PIN) == HIGH ? "YELLOW" :
                    digitalRead(LED3_PIN) == HIGH ? "RED" : "NONE";
      String mode = (long)(manualOverrideUntilMs - millis()) > 0 ? "MANUAL" : "AUTO";
      String body = "color=" + color + "&buzzer=" + (buzzerOn ? "ON" : "OFF") + "&mode=" + mode;
      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      if (!http.begin(client, OUTPUT_REPORT_URL)) return;
      http.addHeader("Content-Type", "application/x-www-form-urlencoded");
      int code = http.POST(body);
      if (code != 200) {
        Serial.print("[Output] report HTTP ");
        Serial.println(code);
      }
      http.end();

    }

    void pollAutomaticStatus() {
      if (WiFi.status() == WL_CONNECTED) {
        WiFiClient client;
        HTTPClient http;
        http.setTimeout(1800);
        if (http.begin(client, STATUS_URL)) {
          int code = http.GET();
          if (code == 200) {
            String body = http.getString();
            String color = outputField(body, "color");
            String buzzer = outputField(body, "buzzer");
            if ((color == "BLUE" || color == "YELLOW" || color == "RED") &&
                (buzzer == "ON" || buzzer == "OFF")) {
              statusReceived = true;
              lastStatusSuccessMs = millis();
              if ((long)(manualOverrideUntilMs - millis()) <= 0) {
                applyAutomaticStatus(color, buzzer == "ON");
              }
              Serial.print("[Status] ");
              Serial.print(color);
              Serial.print(" buzzer ");
              Serial.println(buzzer);
            }
          }
          http.end();
        }
      }
      // A lost website/WiFi connection is itself a red alarm after a short grace period.
      // Read millis() after the HTTP request: using the value from before a successful
      // request underflows against lastStatusSuccessMs and falsely forces RED.
      unsigned long checkedAt = millis();
      if ((!statusReceived && checkedAt > STATUS_TIMEOUT_MS) ||
          (statusReceived && checkedAt - lastStatusSuccessMs > STATUS_TIMEOUT_MS)) {
        if ((long)(manualOverrideUntilMs - checkedAt) <= 0) applyAutomaticStatus("RED", true);
      }
      reportOutputState();
    }

    bool handleSerialOutputCommand(String command) {
      command.toUpperCase();
      int space = command.indexOf(' ');
      if (space < 0) return false;
      String target = command.substring(0, space);
      String state = command.substring(space + 1);
      state.trim();
      if (state != "ON" && state != "OFF") return false;
      return applyOutputCommand(target, state == "ON");
    }

    void feedSpin(int degrees, int spinUs) {
      degrees = constrain(degrees, 1, 180);
      unsigned long spinMs = (unsigned long)(degrees * MS_PER_DEGREE);

      servoBusy = true;
      lastMotorState = (spinUs < STOP_US) ? "ON" : "OFF";

      Serial.print(spinUs < STOP_US ? "Lâ†’R spin ~" : "Râ†’L spin ~");
      Serial.print(degrees);
      Serial.print(" deg for ");
      Serial.print(spinMs);
      Serial.println(" ms");

      // Silence the buzzer while the servo uses the ESP8266 timer.
      if (buzzerOn) noTone(BUZZER_PIN);
      feederServo.attach(SERVO_PIN);
      feederServo.writeMicroseconds(spinUs);
      delay(spinMs);
      servoOff();   // stop here â€” no extra 1500 us "park" twitch

      if (buzzerOn) tone(BUZZER_PIN, 2500);
      servoBusy = false;
      Serial.println("Done. Servo stopped. Ready.");
    }

    void handleUsbServoSerial() {
      while (Serial.available() > 0) {
        char c = Serial.read();

        if (c == '\n' || c == '\r') {
          usbSerialBuffer.trim();
          if (usbSerialBuffer.length() > 0) {
            if (handleSerialOutputCommand(usbSerialBuffer)) {
              usbSerialBuffer = "";
              continue;
            }
            if (servoBusy) {
              Serial.println("Busy â€” wait for stop.");
              usbSerialBuffer = "";
              continue;
            }

            int spinUs = SPIN_LEFT_US;
            String arg = usbSerialBuffer;
            char dir = toupper(arg.charAt(0));
            if (dir == 'L' || dir == 'R') {
              spinUs = (dir == 'L') ? SPIN_LEFT_US : SPIN_RIGHT_US;
              arg = arg.substring(1);
              arg.trim();
              if (arg.length() == 0) arg = String(SPIN_DEGREES);
            }

            bool valid = arg.length() > 0;
            for (unsigned int i = 0; i < arg.length(); i++) {
              if (!isDigit(arg.charAt(i))) {
                valid = false;
                break;
              }
            }

            if (valid) {
              int value = arg.toInt();
              if (value == 0) {
                servoHardStop();
              } else if (value >= 1 && value <= 180) {
                feedSpin(value, spinUs);
              } else {
                Serial.println("Use L, R, L90, R45, 1â€“180, or 0 (stop).");
              }
            } else {
              Serial.println("Use L, R, L90, R45, 1â€“180, or 0 (stop).");
            }
          }
          usbSerialBuffer = "";
        } else {
          usbSerialBuffer += c;
          if (usbSerialBuffer.length() > 24) usbSerialBuffer = "";
        }
      }
    }

    void syncLastWebServoCmdId() {
      if (WiFi.status() != WL_CONNECTED) return;
      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      if (!http.begin(client, SERVO_CMD_URL)) return;
      int code = http.GET();
      if (code == 200) {
        String body = http.getString();
        body.trim();
        int idIdx = body.indexOf("id=");
        if (idIdx >= 0) {
          int amp = body.indexOf('&', idIdx);
          String idStr = (amp > idIdx) ? body.substring(idIdx + 3, amp) : body.substring(idIdx + 3);
          lastWebServoCmdId = idStr.toInt();
          Serial.print("[ServoCmd] synced last id=");
          Serial.println(lastWebServoCmdId);
        }
      }
      http.end();
    }

    void pollWebServoCommands() {
      if (servoBusy || WiFi.status() != WL_CONNECTED) return;

      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      if (!http.begin(client, SERVO_CMD_URL)) return;
      int code = http.GET();
      if (code == 200) {
        String body = http.getString();
        body.trim();
        int idIdx = body.indexOf("id=");
        int stateIdx = body.indexOf("state=");
        if (idIdx >= 0 && stateIdx >= 0) {
          int amp = body.indexOf('&', idIdx);
          long id = ((amp > idIdx) ? body.substring(idIdx + 3, amp) : body.substring(idIdx + 3)).toInt();
          String state = body.substring(stateIdx + 6);
          int ampState = state.indexOf('&');
          if (ampState >= 0) state = state.substring(0, ampState);
          state.toUpperCase();
          state.trim();

          if (id > lastWebServoCmdId) {
            lastWebServoCmdId = id;
            Serial.print("[WEB] New command id=");
            Serial.print(id);
            Serial.print(" state=");
            Serial.print(state);
            int cmdIdx = body.indexOf("cmd=");
            if (cmdIdx >= 0) {
              Serial.print(" cmd=");
              Serial.print(body.substring(cmdIdx + 4));
            }
            Serial.println();
            if (state == "ON") {
              pendingLeft = true;
              pendingRight = false;
            } else if (state == "OFF") {
              pendingRight = true;
              pendingLeft = false;
            }
          }
        }
      } else {
        Serial.print("[WEB] servo_cmd_api HTTP ");
        Serial.println(code);
      }
      http.end();
    }

    String outputField(const String& body, const String& key) {
      String needle = key + "=";
      int start = body.indexOf(needle);
      if (start < 0) return "";
      start += needle.length();
      int end = body.indexOf('&', start);
      return end < 0 ? body.substring(start) : body.substring(start, end);
    }

    void syncOutputCommandId() {
      if (WiFi.status() != WL_CONNECTED || outputCmdSynced) return;
      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      if (!http.begin(client, String(OUTPUT_CMD_URL) + "?latest=1")) return;
      int code = http.GET();
      if (code == 200) {
        String body = http.getString();
        if (body.startsWith("id=")) {
          lastWebOutputCmdId = body.substring(3).toInt();
          outputCmdSynced = true;
          Serial.print("[Output] synced last id=");
          Serial.println(lastWebOutputCmdId);
        }
      }
      http.end();
    }

    void pollOutputCommands() {
      if (WiFi.status() != WL_CONNECTED) return;
      if (!outputCmdSynced) {
        syncOutputCommandId();
        return;
      }
      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);
      String url = String(OUTPUT_CMD_URL) + "?after=" + String(lastWebOutputCmdId);
      if (!http.begin(client, url)) return;
      int code = http.GET();
      if (code == 200) {
        String body = http.getString();
        body.trim();
        if (body != "NONE") {
          long id = outputField(body, "id").toInt();
          String target = outputField(body, "target");
          String state = outputField(body, "state");
          http.end();
          if (id > lastWebOutputCmdId && (state == "ON" || state == "OFF") &&
              applyOutputCommand(target, state == "ON")) {
            lastWebOutputCmdId = id;
          }
          return;
        }
      } else {
        Serial.print("[Output] command poll HTTP ");
        Serial.println(code);
      }
      http.end();
    }

    void runPendingServoJobs() {
      if (servoBusy) return;
      if (pendingLeft) {
        pendingLeft = false;
        Serial.println("[Web] Servo ON â†’ L45");
        feedSpin(SPIN_DEGREES, SPIN_LEFT_US);
        return;
      }
      if (pendingRight) {
        pendingRight = false;
        Serial.println("[Web] Servo OFF â†’ R45");
        feedSpin(SPIN_DEGREES, SPIN_RIGHT_US);
      }
    }

    // â”€â”€ Parse sensor packet â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    String extractValue(String data, String key) {
      String search = key + ":";
      int startIdx = data.indexOf(search);
      if (startIdx == -1) return "NULL";
      startIdx += search.length();
      int endIdx = data.indexOf(",", startIdx);
      if (endIdx == -1) endIdx = data.length();
      return data.substring(startIdx, endIdx);
    }

    void sendToDatabase(String temp, String ph, String ntu, String tds) {
      if (WiFi.status() != WL_CONNECTED) {
        if (millis() - lastWifiAttempt > 30000) {
          connectWiFi();
        }
        if (WiFi.status() != WL_CONNECTED) {
          Serial.println("[WiFi] Not connected â€” skipping upload.");
          return;
        }
      }

      WiFiClient client;
      HTTPClient http;
      http.setTimeout(1500);

      http.begin(client, SERVER_URL);
      http.addHeader("Content-Type", "application/x-www-form-urlencoded");

      String postBody = "temperature=" + temp
                      + "&ph="         + ph
                      + "&turbidity="  + ntu
                      + "&tds="        + tds;

      int httpCode = http.POST(postBody);

      Serial.print("[HTTP] Response code: ");
      Serial.println(httpCode);

      if (httpCode == 200) {
        Serial.print("[HTTP] ");
        Serial.println(http.getString());
      } else {
        Serial.print("[HTTP] Failed: ");
        Serial.println(http.getString());
      }

      http.end();
    }

    void handleArduinoSerial() {
      while (arduinoSerial.available() > 0) {
        char c = arduinoSerial.read();

        if (c == '\n') {
          receivedLine.trim();

          if (receivedLine.length() > 0 && receivedLine.startsWith("TEMP:")) {
            Serial.println("---- New Reading ----");
            Serial.println("Raw: " + receivedLine);

            String temp = extractValue(receivedLine, "TEMP");
            String ph   = extractValue(receivedLine, "PH");
            String ntu  = extractValue(receivedLine, "NTU");
            String tds  = extractValue(receivedLine, "TDS");

            Serial.println("Temperature : " + temp + " C");
            Serial.println("pH          : " + ph);
            Serial.println("Turbidity   : " + ntu + " NTU");
            Serial.println("TDS         : " + tds + " ppm");
            Serial.println("---------------------");

            sendToDatabase(temp, ph, ntu, tds);
          }

          receivedLine = "";
        } else {
          receivedLine += c;
        }
      }
    }

    void setup() {
      Serial.begin(115200);
      arduinoSerial.begin(ARDUINO_BAUD);
      delay(1000);

      pinMode(TRIG_PIN, OUTPUT);
      pinMode(ECHO_PIN, INPUT);
      digitalWrite(TRIG_PIN, LOW);

      // Set active-HIGH LEDs OFF after boot. GPIO0/GPIO2 boot levels are
      // determined by the physical circuit before setup() begins.
      digitalWrite(LED1_PIN, LOW);
      digitalWrite(LED2_PIN, LOW);
      digitalWrite(LED3_PIN, LOW);
      pinMode(LED1_PIN, OUTPUT);
      pinMode(LED2_PIN, OUTPUT);
      pinMode(LED3_PIN, OUTPUT);
      digitalWrite(BUZZER_PIN, LOW);
      pinMode(BUZZER_PIN, OUTPUT);
      noTone(BUZZER_PIN);

      servoHardStop();

      Serial.println("\n================================");
      Serial.println("WeMos Receiver + Feeder + LEDs + Buzzer");
      Serial.println("Pairs with: all_sensors_no_shield2");
      Serial.println("================================");
      Serial.println("Pins (no conflict):");
      Serial.println("  SoftSerial D5/D6 | Trig D3 | Echo D4 | Servo D7");
      Serial.println("  BLUE D9 | YELLOW D2 | RED D8 | Buzzer D10");
      Serial.println("Arduino link:");
      Serial.println("  Uno D10 â†’ WeMos D5 (divider) | Uno D11 â†’ D6 | GND");
      Serial.println("Servo USB cmds: L, R, L90, R45, 1-180, 0");
      Serial.println("Output USB cmds: LED1 ON/OFF, LED2 ON/OFF, LED3 ON/OFF, BUZZER ON/OFF, ALL ON/OFF");
      Serial.println("--------------------------------");

      connectWiFi();
      Serial.print("[HTTP] Sensors â†’ ");
      Serial.println(SERVER_URL);
      Serial.print("[HTTP] Feeder  â†’ ");
      Serial.println(FEEDER_URL);
      Serial.print("[HTTP] Servo   â†’ ");
      Serial.println(SERVO_CMD_URL);
      Serial.print("[HTTP] Outputs -> ");
      Serial.println(OUTPUT_CMD_URL);
      Serial.print("[HTTP] Status  -> ");
      Serial.println(STATUS_URL);
      Serial.print("[HTTP] Report  -> ");
      Serial.println(OUTPUT_REPORT_URL);
      Serial.println("[WEB] Polling servo_cmd_api.php every 1.5s");
      Serial.println("[WEB] If you do NOT see this line, you uploaded the wrong tab (sketch_sepNNa).");
      Serial.println("[WEB] Open wemos_with_led_and_buzzer_update.ino");

      printDistance();
      lastDistanceMs = millis();
      syncLastWebServoCmdId();
      syncOutputCommandId();
      pollAutomaticStatus();
      lastStatusPollMs = millis();

      Serial.println("Waiting for Arduino + website servo + USB cmds...");
      Serial.println("After upload, click Servo ON on the website once more.");
      Serial.println("--------------------------------");
    }

    void loop() {
      handleUsbServoSerial();
      handleArduinoSerial();
      runPendingServoJobs();

      unsigned long now = millis();
      if (!servoBusy && (now - lastServoCmdPollMs >= SERVO_CMD_POLL_MS)) {
        lastServoCmdPollMs = now;
        pollWebServoCommands();
      }
      if (!servoBusy && (now - lastOutputCmdPollMs >= OUTPUT_CMD_POLL_MS)) {
        lastOutputCmdPollMs = now;
        pollOutputCommands();
      }
      if (!servoBusy && (now - lastStatusPollMs >= STATUS_POLL_MS)) {
        lastStatusPollMs = now;
        pollAutomaticStatus();
      }
      if (!servoBusy && (now - lastDistanceMs >= DISTANCE_INTERVAL_MS)) {
        lastDistanceMs = now;
        printDistance();
      }
    }
