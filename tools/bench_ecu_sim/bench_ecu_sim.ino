#include <Arduino.h>
const uint8_t PIN_CRANK=2, PIN_CAM=3, PIN_INJ=4, PIN_COIL=5, PIN_LIN=6, PIN_PWM=9;
volatile uint16_t rpm_target=1200, inj_us=3200;
volatile uint8_t tooth_idx=0;
volatile bool tooth_hi=false;
volatile uint32_t inj_off_us=0, coil_off_us=0;

static void send_lin_byte(uint8_t v){
  noInterrupts(); digitalWrite(PIN_LIN,LOW); delayMicroseconds(52);
  for(uint8_t i=0;i<8;i++){ digitalWrite(PIN_LIN,(v>>i)&1?HIGH:LOW); delayMicroseconds(52); }
  digitalWrite(PIN_LIN,HIGH); delayMicroseconds(52); interrupts();
}
static void send_lin_frame(uint8_t id6, const uint8_t *d, uint8_t len){
  noInterrupts(); digitalWrite(PIN_LIN,LOW); delayMicroseconds(676); digitalWrite(PIN_LIN,HIGH); delayMicroseconds(52); interrupts();
  send_lin_byte(0x55);
  uint8_t p0=((id6>>0)^(id6>>1)^(id6>>2)^(id6>>4))&1, p1=(~((id6>>1)^(id6>>3)^(id6>>4)^(id6>>5)))&1;
  uint8_t pid=(id6&0x3F)|(p0<<6)|(p1<<7); send_lin_byte(pid);
  uint16_t sum=pid;
  for(uint8_t i=0;i<len;i++){ send_lin_byte(d[i]); sum+=d[i]; if(sum>=256) sum=(sum&0xFF)+1; }
  send_lin_byte((uint8_t)(~sum));
}
void setup(){
  for(uint8_t p=2;p<=6;p++) pinMode(p,OUTPUT);
  pinMode(PIN_PWM,OUTPUT); digitalWrite(PIN_LIN,HIGH); analogWrite(PIN_PWM,96); Serial.begin(115200);
}
void loop(){
  static uint32_t lt=0, ll=0, lp=0; uint32_t nu=micros(), nm=millis();
  if(nm-lp>=50){ lp=nm; int a0=analogRead(A0), a1=analogRead(A1);
    rpm_target=(a0>20&&a0<1005)?map(a0,0,1023,600,6500):1200;
    inj_us=(a1>20&&a1<1005)?map(a1,0,1023,1500,8000):3200;
  }
  uint32_t ht=max(40UL, 60000000UL/((uint32_t)rpm_target*120UL));
  if(nu-lt>=ht){ lt=nu; uint8_t tr=tooth_idx%60;
    if(!tooth_hi){
      if(tr<58) digitalWrite(PIN_CRANK,HIGH);
      digitalWrite(PIN_CAM,(tooth_idx>=5&&tooth_idx<=12)?HIGH:LOW);
      if(tooth_idx==15){ digitalWrite(PIN_INJ,HIGH); inj_off_us=nu+inj_us; }
      if(tooth_idx==50){ digitalWrite(PIN_COIL,HIGH); coil_off_us=nu+2800; }
      tooth_hi=true;
    } else { digitalWrite(PIN_CRANK,LOW); tooth_hi=false; tooth_idx=(tooth_idx+1)%120; }
  }
  if(inj_off_us&&(int32_t)(nu-inj_off_us)>=0){ digitalWrite(PIN_INJ,LOW); inj_off_us=0; }
  if(coil_off_us&&(int32_t)(nu-coil_off_us)>=0){ digitalWrite(PIN_COIL,LOW); coil_off_us=0; }
  if(nm-ll>=40){ ll=nm; uint8_t pl[4]={(uint8_t)(rpm_target>>8),(uint8_t)rpm_target,(uint8_t)(inj_us/100),0xA5}; send_lin_frame(0x14,pl,4); }
}
