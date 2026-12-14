"""Interfaz mínima entre el motor y la UI. NullUI no hace nada (modo consola)."""


class NullUI:
    def state(self, s): pass            # loading | idle | muted | listening | hearing | thinking | speaking
    def level(self, x): pass            # 0..1, energía de la voz (tuya o del asistente)
    def user(self, text): pass          # lo que dijiste o escribiste
    def token(self, text): pass         # trozo de la respuesta del asistente (streaming)
    def reply_done(self): pass
    def tool(self, name, args): pass
    def tool_done(self, name, ok): pass  # resultado de la herramienta
    def clear_chat(self): pass
    def notice(self, text): pass
    def emotion(self, name): pass       # happy | sad | surprised | love | perk | ring
    def toast(self, text): pass         # aviso breve en pantalla
    def confirm(self, question): pass
    def confirm_done(self): pass
    def need_info(self, info): pass     # falta un dato (la hora de un recordatorio): tarjeta para completarlo tocando
    def need_info_done(self): pass
