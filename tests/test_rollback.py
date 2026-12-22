#!/usr/bin/env python3
"""Volver a la versión anterior (a mano y sola si la nueva no arranca):  python -m tests.test_rollback"""
import json
import unittest

import bootguard
from nova.core import updater
from tests.test_updater import Repos, git


class Volver(Repos):
    def update(self):
        self.publish(msg="versión nueva")
        r = updater.apply(self.user)
        self.assertTrue(r.ok, r.message)
        return r

    def test_actualizar_anota_de_donde_vienes(self):
        before = git(self.user, "rev-parse", "HEAD")
        self.update()
        last = bootguard.last_update()
        self.assertEqual(last["from"], before)
        self.assertEqual(last["to"], git(self.user, "rev-parse", "HEAD"))
        self.assertEqual(json.loads(bootguard.STATE.read_text())["pending"]["starts"], 0)

    def test_volver_a_mano_y_no_ofrecer_otra_vez_el_mismo_commit(self):
        before = git(self.user, "rev-parse", "HEAD")
        self.update()
        ok, why, _ = updater.can_rollback(self.user)
        self.assertTrue(ok, why)
        r = updater.rollback(self.user)
        self.assertTrue(r.ok, r.message)
        self.assertEqual(git(self.user, "rev-parse", "HEAD"), before)
        self.assertEqual((self.user / "main.py").read_text(), "v1")
        info = updater.check(self.user)                                       # el remoto sigue por delante…
        self.assertEqual(info.state, updater.AVAILABLE)
        self.assertTrue(updater.skipped(info))                               # …pero no se vuelve a ofrecer ESE commit
        self.publish(text="v3", msg="arreglo de la versión nueva")
        self.assertFalse(updater.skipped(updater.check(self.user)))          # uno más nuevo sí
        self.assertFalse(updater.can_rollback(self.user)[0])                 # y ya no se puede volver más atrás

    def test_no_borra_cambios_tuyos(self):
        self.update()
        (self.user / "main.py").write_text("mi cambio")
        ok, why, _ = updater.can_rollback(self.user)
        self.assertFalse(ok)
        self.assertIn("sin guardar", why)
        self.assertFalse(updater.rollback(self.user).ok)
        self.assertEqual((self.user / "main.py").read_text(), "mi cambio")

    def test_sin_actualizaciones_no_hay_a_donde_volver(self):
        self.assertFalse(updater.can_rollback(self.user)[0])
        self.assertFalse(updater.rollback(self.user).ok)

    def test_tus_propios_commits_impiden_volver(self):
        self.update()
        self.commit(self.user, "mio.py", "x", "algo mío")
        ok, why, _ = updater.can_rollback(self.user)
        self.assertTrue(ok, why)                                              # lo mío está por encima: el commit anterior sigue siendo ancestro
        git(self.user, "reset", "--hard", "-q", "HEAD~2")                     # pero si ya no lo es…
        self.assertFalse(updater.can_rollback(self.user)[0])


class ArranqueVigilado(Repos):
    def setUp(self):
        super().setUp()
        self.publish(msg="versión rota")
        self.before = git(self.user, "rev-parse", "HEAD")
        self.assertTrue(updater.apply(self.user).ok)

    def test_si_abre_bien_se_deja_de_vigilar(self):
        self.assertEqual(bootguard.start(self.user), "")
        bootguard.confirm()
        self.assertNotIn("pending", json.loads(bootguard.STATE.read_text()))
        for _ in range(5):
            self.assertEqual(bootguard.start(self.user), "")                 # arrancar mil veces después no vuelve atrás
        self.assertNotEqual(git(self.user, "rev-parse", "HEAD"), self.before)

    def test_dos_arranques_sin_abrirse_y_el_tercero_vuelve_atras(self):
        self.assertEqual(bootguard.start(self.user), "")                     # 1.º: no llega a abrirse (no hay confirm)
        self.assertEqual(bootguard.start(self.user), "")                     # 2.º: tampoco
        note = bootguard.start(self.user)                                    # 3.º: antes de abrir, vuelve a la anterior
        self.assertIn("no llegó a abrirse", note)
        self.assertEqual(git(self.user, "rev-parse", "HEAD"), self.before)
        notice = bootguard.take_rollback_notice()
        self.assertTrue(notice and notice["reason"])
        self.assertIsNone(bootguard.take_rollback_notice())                  # el aviso sale una sola vez
        self.assertEqual(bootguard.start(self.user), "")                     # y ya no hay nada vigilado

    def test_con_cambios_tuyos_no_se_vuelve_atras_a_ciegas(self):
        (self.user / "main.py").write_text("mi cambio")
        bootguard.start(self.user)
        bootguard.start(self.user)
        self.assertIn("no pude volver atrás", bootguard.start(self.user))
        self.assertEqual((self.user / "main.py").read_text(), "mi cambio")

    def test_un_estado_roto_no_impide_arrancar(self):
        bootguard.STATE.write_text("{no es json")
        self.assertEqual(bootguard.start(self.user), "")
        bootguard.confirm()


if __name__ == "__main__":
    unittest.main()
