"""La boîte noire vue d'une application sur un bureau : ``QSettings().value(boite_noire.CLE)`` n'y est jamais posée (None),
``poser_precedente`` ne fait rien, ``qInfo`` passe sans erreur ; l'application lit et écrit les mêmes noms Qt qu'en ligne
(SmartTeacher, [DAP-33], W1284)."""

from qtpy6.QtCore import QSettings, qInfo
from qtpy6.web import boite_noire


def test_la_boite_precedente_est_absente_en_natif(app, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path))
    boite_noire.poser_precedente(app)
    assert boite_noire.precedente() is None
    assert QSettings().value(boite_noire.CLE) is None
    qInfo("une ligne de la boîte noire, sur la sortie d'erreur en natif")
    boite_noire.noter("sans effet en natif")
