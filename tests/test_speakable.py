"""Texto para voz: fechas, horas, unidades, dinero y marcadores pasan a palabras (suena natural con cualquier voz); lo demás queda igual."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nova.voice import speakable as sp
from nova.voice import tts


class Dates(unittest.TestCase):
    def test_dates_with_a_year_become_words(self):
        for raw, want in (("El 06/12/2026 es domingo.", "El 6 de diciembre de 2026 es domingo."), ("Es el 2026-12-06.", "Es el 6 de diciembre de 2026."),
                          ("Fecha 6-12-26.", "Fecha 6 de diciembre de 2026."), ("Nació el 1/3/1990", "Nació el 1 de marzo de 1990")):
            self.assertEqual(sp.speakable(raw), want)

    def test_things_that_only_look_like_dates_are_left_alone(self):
        for t in ("Nació el 6/12.", "Tiene 3/4 de tanque", "Versión 2.5.1 lista", "Código 12-34-56", "Llama al 555-1234."):
            self.assertEqual(sp.speakable(t), t)


class Times(unittest.TestCase):
    def test_clock_times(self):
        for raw, want in (("Son las 15:30.", "Son las 15 y 30."), ("Son las 05:12 de la mañana.", "Son las 5 y 12 de la mañana."), ("A la 1:05 hay reunión.", "A la una y 5 hay reunión."),
                          ("Nos vemos a las 3:30 p. m.", "Nos vemos a las 3 y 30 de la tarde"), ("A las 8:00 a.m. salgo", "A las 8 de la mañana salgo"),
                          ("a las 9:45 p. m.", "a las 9 y 45 de la noche"), ("La reunión es 9:00.", "La reunión es las 9.")):
            self.assertEqual(sp.speakable(raw), want)

    def test_impossible_times_and_longer_codes_are_not_touched(self):
        for t in ("Son las 25:00", "Son las 7:75", "Código 12:34:56"):
            self.assertEqual(sp.speakable(t), t)


class Units(unittest.TestCase):
    def test_units_get_their_spanish_name_and_plural(self):
        for raw, want in (("Va a 5 km/h.", "Va a 5 kilómetros por hora."), ("Hace 22°C afuera.", "Hace 22 grados afuera."), ("Hace 1°C.", "Hace 1 grado."),
                          ("Mide 3,5 m y pesa 2 kg.", "Mide 3,5 metros y pesa 2 kilos."), ("Falta 1 h.", "Falta 1 hora."), ("En 45 min.", "En 45 minutos."),
                          ("Descargué 2 GB en 3 s.", "Descargué 2 gigabytes en 3 segundos."), ("Tiene 3 l de agua", "Tiene 3 litros de agua"), ("70°F", "70 grados Fahrenheit"),
                          ("a 120 km/h", "a 120 kilómetros por hora"), ("Mide 10 cm.", "Mide 10 centímetros.")):
            self.assertEqual(sp.speakable(raw), want)

    def test_letters_without_a_number_before_them_are_not_units(self):
        for t in ("Plan B", "Voy a la m", "la letra s", "Mi casa es la 12-B", "Una h muda", "El lunes 5 de enero"):
            self.assertEqual(sp.speakable(t), t)

    def test_words_that_merely_start_like_a_unit_are_untouched(self):
        for t in ("Tengo 5 minutos libres", "Tengo 2 horas", "Son 3 metros", "Pasaron 4 segundos"):
            self.assertEqual(sp.speakable(t), t)

    def test_percent_is_left_for_the_voice_which_reads_it_right(self):
        self.assertEqual(sp.speakable("Hay un 60% de probabilidad."), "Hay un 60% de probabilidad.")


class Money(unittest.TestCase):
    def test_currency(self):
        self.assertEqual(sp.speakable("Cuesta $100 o 5€."), "Cuesta 100 pesos o 5 euros.")
        self.assertEqual(sp.speakable("Cuesta $1."), "Cuesta 1 peso.")
        self.assertEqual(sp.speakable("Cuesta $100", "dólares"), "Cuesta 100 dólares")
        self.assertEqual(sp.speakable("Son US$20 y 1 USD"), "Son 20 dólares y 1 dólar")
        self.assertEqual(sp.speakable("€1,5"), "1,5 euros")


class Marks(unittest.TestCase):
    def test_scores_and_ranges_read_as_a(self):
        for raw, want in (("Ganó 3-1.", "Ganó 3 a 1."), ("Años 2020-2024.", "Años 2020 a 2024."), ("De 10-15 minutos.", "De 10 a 15 minutos.")):
            self.assertEqual(sp.speakable(raw), want)

    def test_phone_numbers_and_step_lists_are_not_ranges(self):
        for t in ("Llama al 555-1234.", "Pasos 1-2-3.", "Mi casa es la 12-B"):
            self.assertEqual(sp.speakable(t), t)

    def test_abbreviations_and_symbols(self):
        self.assertEqual(sp.speakable("Dr. Pérez, p. ej. hoy, etc."), "doctor Pérez, por ejemplo hoy, etcétera")
        self.assertEqual(sp.speakable("Lo hizo en EE. UU. & Canadá"), "Lo hizo en Estados Unidos y Canadá")
        self.assertEqual(sp.speakable("De A -> B"), "De A, B")

    def test_plain_text_is_identical_and_empty_is_safe(self):
        for t in ("Hola, ¿cómo estás?", "Abrí Firefox.", "Listo, puse música tranquila.", ""):
            self.assertEqual(sp.speakable(t), t)
        self.assertEqual(sp.speakable("   ").strip(), "")
        self.assertIsNone(sp.speakable(None))


class Integration(unittest.TestCase):
    def test_what_is_spoken_is_normalised_but_urls_and_markdown_still_go(self):
        out = tts.clean_for_speech("**Hoy** hay 22°C y viento a 5 km/h. Más en https://x.com/y el 06/12/2026 🌞")
        self.assertEqual(out, "Hoy hay 22 grados y viento a 5 kilómetros por hora. Más en el 6 de diciembre de 2026")

    def test_the_currency_word_comes_from_the_settings(self):
        with mock.patch.object(tts.config, "CURRENCY_WORD", "soles"):
            self.assertEqual(tts.clean_for_speech("Cuesta $20"), "Cuesta 20 soles")


if __name__ == "__main__":
    unittest.main()
