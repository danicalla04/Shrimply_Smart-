
#define LED1 D9
#define LED2 D11
#define LED3 D12
#define BUZZER D10

String command = "";

void setup() {
  Serial.begin(115200);

  pinMode(LED1, OUTPUT);
  pinMode(LED2, OUTPUT);
  pinMode(LED3, OUTPUT);
  pinMode(BUZZER, OUTPUT);

  digitalWrite(LED1, LOW);
  digitalWrite(LED2, LOW);
  digitalWrite(LED3, LOW);
  noTone(BUZZER);

  Serial.println("WEMOS D1 R1 READY!");
  Serial.println("Commands:");
  Serial.println("ALL ON / ALL OFF");
  Serial.println("LED1 ON / LED1 OFF");
  Serial.println("LED2 ON / LED2 OFF");
  Serial.println("LED3 ON / LED3 OFF");
  Serial.println("BUZZER ON / BUZZER OFF");
}

void loop() {
  if (Serial.available()) {
    command = Serial.readStringUntil('\n');
    command.trim();
    command.toUpperCase();

    if (command == "ALL ON") {
      digitalWrite(LED1, HIGH);
      digitalWrite(LED2, HIGH);
      digitalWrite(LED3, HIGH);
      tone(BUZZER, 2500);
      Serial.println("EVERYTHING ON");
    }
    else if (command == "ALL OFF") {
      digitalWrite(LED1, LOW);
      digitalWrite(LED2, LOW);
      digitalWrite(LED3, LOW);
      noTone(BUZZER);
      Serial.println("EVERYTHING OFF");
    }
    else if (command == "LED1 ON") {
      digitalWrite(LED1, HIGH);
    }
    else if (command == "LED1 OFF") {
      digitalWrite(LED1, LOW);
    }
    else if (command == "LED2 ON") {
      digitalWrite(LED2, HIGH);
    }
    else if (command == "LED2 OFF") {
      digitalWrite(LED2, LOW);
    }
    else if (command == "LED3 ON") {
      digitalWrite(LED3, HIGH);
    }
    else if (command == "LED3 OFF") {
      digitalWrite(LED3, LOW);
    }
    else if (command == "BUZZER ON") {
      tone(BUZZER, 2500);
    }
    else if (command == "BUZZER OFF") {
      noTone(BUZZER);
    }
    else {
      Serial.println("INVALID COMMAND");
    }
  }
}
