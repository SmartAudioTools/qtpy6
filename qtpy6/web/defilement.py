"""``ZoneDefilante`` : une QScrollArea dont le défilement, dans le navigateur, ne repeint que la bande qui entre.

Qt-WASM n'a pas de défilement de surface (``QWasmBackingStore`` n'a pas de ``scroll()``) : chaque pas de défilement y
repeint TOUT le viewport, et chaque pixel coûte en WebAssembly. Mesuré sur le lecteur de SmartTeacher le 02/10/2026,
à l'échelle 2 (1772 × 1494 px) : 12 à 28 ms par image, là où l'écran en accorde 16,7, d'où des images perdues pendant une
animation de défilement. En natif, ``QRasterBackingStore::scroll`` décale les pixels de sa surface et seule la bande
nouvelle est peinte, ce qui explique qu'à la même échelle le bureau ne bronche pas.

Ici, le geste du natif, fait à la main : le contenu est déplacé sans que Qt ne salisse rien (``WA_UpdatesDisabled`` sur le
contenu le temps du déplacement), la bande qui entre est demandée au contenu, et à l'``UpdateRequest`` qui précède la
peinture de l'image, les lignes de l'image de Qt (celle du backing store) qui couvrent le viewport sont décalées ligne à
ligne, sur la largeur du viewport seulement (rien d'autre ne bouge, ni la barre de défilement, ni ce qui borde la zone).
Qt peint alors la bande, mais ne recopie vers le canevas que ce qu'il a peint : le viewport décalé lui est donc envoyé
explicitement (``backingStore().flush``). Sans cet envoi, la bande seule arrivait à l'écran et le reste du viewport y
restait à l'ancienne position (mesuré le 02/10/2026 sur le bac à l'échelle 2 : jusqu'à 1,2 million de pixels faux
pendant une animation, vu aussi par l'utilisateur sur son écran) ; l'ancien moyen, un pixel du coin opposé demandé pour
que l'englobant recopié soit le viewport entier, ne suffit pas sur le chemin de la pompe d'animation.
L'image de Qt n'est atteignable que pendant un Paint (le ``paintDevice()`` du moteur de peinture d'un widget) : elle
est relevée une fois, au premier Paint qui suit une ``UpdateRequest`` de la fenêtre (le Paint d'un ``render()`` ou
d'un ``grab()`` peindrait ailleurs, dans un QPixmap), et gardée, l'objet C++ vivant autant que le backing store (lâchée
si la fenêtre se cache ou change de fenêtre native, et vérifiée à sa taille avant chaque usage).

*Mesuré, et à savoir : ``QWasmBackingStore::beginPaint`` EFFACE (transparent) la région à peindre avant que les widgets
ne peignent, et c'est pourquoi le décalage se fait à l'``UpdateRequest`` et non au Paint : fait au Paint, il recopiait
la bande déjà effacée seize lignes plus haut, une raie blanche à chaque pas. ``viewport().update(rect)`` ne repeint
RIEN quand le contenu opaque couvre le viewport (Qt retranche les enfants opaques de la région à peindre et ne la
propage pas à l'enfant), ``window().update(rect)`` pas davantage : la bande se demande au viewport ET à chacun de ses
descendants qu'elle touche (``_salir`` : le contenu retranche à son tour ses propres enfants opaques, l'en-tête d'un
QTableWidget, qui restait vide sur l'écran réel). Écartés, mesurés avant : décaler le canevas lui-même par ``drawImage``
(Qt-WASM l'écrase entier à chaque image) ; décaler l'``ImageData`` attrapé au passage de ``putImageData`` (juste tant
que Qt n'y recopie que la bande, mais dès que la barre de défilement est peinte dans la même image, Qt recopie le
viewport entier depuis son image, restée ancienne : un patchwork).*

Ce que ce raccourci laisse derrière lui : un ``repaint()`` entre le pas et l'image suivante peint avant le décalage, et
tout est alors repeint à l'image suivante (juste, mais au prix d'un repeint complet). Le raccourci ne s'applique qu'à un
pas vertical plus petit que le viewport, à une échelle entière (à 1,25 ou 1,5 le décalage tomberait entre deux lignes)
et une fois l'image de Qt relevée ; sinon, et en natif, une QScrollArea ordinaire."""

from qtpy6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from qtpy6.QtGui import QImage, QPainter, QRegion
from qtpy6.QtWidgets import QApplication, QScrollArea, QStyle, QStyleOption, QWidget

from . import navigateur

ACTIF = True  # False : le défilement ordinaire de Qt-WASM, pour le mesurer contre celui-ci (sonde de SmartTeacher)


class ZoneDefilante(QScrollArea):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._dy = 0  # décalage du viewport (px logiques, vers le bas si positif) dû à l'image de Qt à la prochaine image
        self._opacifieur = _Opacifieur(self)

    def setWidget(self, widget):
        if self.widget() is not None:
            self._opacifieur.lacher(self.widget())
        super().setWidget(widget)
        self._opacifieur.suivre(widget)

    def takeWidget(self):
        widget = super().takeWidget()
        if widget is not None:
            self._opacifieur.lacher(widget)
        return widget

    def showEvent(self, evenement):
        super().showEvent(evenement)
        if ACTIF and navigateur():
            QTimer.singleShot(0, self, self._amorcer)  # après l'affichage, pas pendant la construction de l'écran

    def _amorcer(self):
        """Le relais posé et l'image de Qt relevée dès l'affichage, au repos, et non au premier pas : sans image, le premier
        pas repeint tout le viewport, et le relevé s'étale sur l'image suivante (mesuré le 02/10/2026 sur le bac à
        l'échelle 2 : les deux premières images de la première descente à 31-82 ms sur sept passes, 10 ms au plus une
        fois amorcé). Un pixel sali dans le widget le plus profond qui le couvre suffit à provoquer l'UpdateRequest et le
        Paint ; le filtre d'application n'est posé que le temps de ce Paint (``_Relais.amorcer``)."""
        if self.isVisible() and (_Relais.seul is None or _Relais.seul.images.get(self.window().windowHandle()) is None):
            _Relais.amorcer(self.window())
            _salir(self.viewport(), QRect(0, 0, 1, 1))

    def scrollContentsBy(self, dx, dy):
        contenu, vue = self.widget(), self.viewport()
        r = vue.devicePixelRatioF()
        if (not ACTIF or not navigateur() or dx or not dy or contenu is None or not contenu.updatesEnabled()
                or r != int(r) or (_qt_decale() and opaque(contenu))):
            if self._dy:  # un pas précédent qui attendait son décalage ne l'aura pas : tout le viewport à repeindre
                _salir(vue, vue.rect())
            self._poser(0)
            super().scrollContentsBy(dx, dy)
            return
        _Relais.installer()  # au premier pas seulement : construire un écran sous un filtre d'application, c'était
        # 138 000 appels Python avant le premier affichage (lecteur de SmartTeacher, mesuré le 02/10/2026)
        contenu.setAttribute(Qt.WidgetAttribute.WA_UpdatesDisabled, True)
        try:
            super().scrollContentsBy(dx, dy)  # le contenu est déplacé, rien n'est marqué sale
        finally:
            contenu.setAttribute(Qt.WidgetAttribute.WA_UpdatesDisabled, False)
        self._poser(self._dy + dy)  # un pas avant que le précédent ne soit peint : les deux se cumulent, bande comprise
        if abs(self._dy) >= vue.height():
            self._poser(0)
            _salir(vue, vue.rect())
            return
        bande = abs(self._dy)
        _salir(vue, QRect(0, 0 if self._dy > 0 else vue.height() - bande, vue.width(), bande))
        # ce qui flotte sur le viewport sans défiler (un enfant du viewport autre que le contenu : la barre de boutons qui
        # suit l'éditeur de SmartTeacher) est décalé avec les lignes : sa place repeinte, et celle où son image tombe
        # (le professeur, 08/12/2026, [SE-23] : « barre d'outils qui s'affiche plusieurs fois, certainement à cause d'un
        # fond qui ne se redessine pas »)
        for enfant in vue.children():
            if isinstance(enfant, QWidget) and enfant is not contenu and not enfant.isWindow() and enfant.isVisible():
                _salir(vue, enfant.geometry())
                _salir(vue, enfant.geometry().translated(0, self._dy))

    def repeindre(self):
        """La vue entière repeinte, contenu et ce qui flotte dessus compris, en natif comme dans le navigateur.
        ``viewport().update()`` n'y suffit pas : Qt retranche de la région d'un widget ses enfants opaques sans la leur
        transmettre (l'éditeur de code d'une question restait tel quel : la barre qui suit l'éditeur de SmartTeacher
        laissait ses copies peintes sur le voile)."""
        _salir(self.viewport(), self.viewport().rect())

    def _poser(self, dy):
        """``_dy``, et la zone inscrite au relais tant qu'il est non nul : seules celles-là y sont visitées."""
        self._dy = dy
        if _Relais.seul is not None:
            (_Relais.seul.decalees.add if dy else _Relais.seul.decalees.discard)(self)

    def _decaler_image(self, image):
        """Avant que Qt ne peigne : les lignes du viewport décalées dans ``image``, ou tout repeint si elle manque."""
        dy = self._dy
        self._poser(0)
        vue = self.viewport()
        r = int(vue.devicePixelRatioF())
        if image is None or image.size() != vue.window().size() * r:
            _salir(vue, vue.rect())
            return
        p = vue.mapTo(vue.window(), QPoint(0, 0))
        decaler_lignes(image, p.x() * r, p.y() * r, vue.width() * r, vue.height() * r, dy * r)
        # Qt-WASM n'envoie au canevas que ce qu'il peint : les lignes décalées hors de la bande, il faut les lui envoyer
        vue.window().backingStore().flush(QRegion(QRect(p, vue.size())), vue.window().windowHandle())


def _qt_decale() -> bool:
    """Le Qt du navigateur décale lui-même la surface d'un contenu opaque (``QWasmBackingStore::scroll``) : le
    Pyodide-PySide6 de qtpy6 depuis 0.29.3.7 (``wasm/patches/qtbase-wasm-defilement.patch``), pas le Pyodide-Qt de PyQt6
    (JarrettSJohnson, 0.29.3.0). Aucun marqueur n'est lisible à l'exécution : la liaison décide, et
    ``test_le_qt_qui_decale_est_celui_qui_est_servi`` échoue si une version épinglée de ``versions.json`` change."""
    from qtpy6 import API  # noqa: PLC0415 - liaison choisie à l'import de qtpy6

    return API == "pyside6"


def opaque(widget: QWidget) -> bool:
    """``widget`` opaque au sens de Qt (``QWidgetPrivate::updateIsOpaque``, Qt 6.10, hors fenêtre) : c'est la condition
    pour que Qt décale ses pixels au lieu de tout repeindre (``moveRect``, ``scrollRect`` : ``accelerateScroll``). Un fond
    posé par la seule feuille de style (``WA_StyledBackground``) ne compte pas ; ``autoFillBackground`` avec le pinceau
    opaque que la feuille de style pose au rôle de fond, si. Lu à chaque pas sur le widget réel."""
    if widget.graphicsEffect() is not None:
        return False
    if widget.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent) or widget.testAttribute(Qt.WidgetAttribute.WA_PaintOnScreen):
        return True
    pinceau = widget.palette().brush(widget.backgroundRole())
    return widget.autoFillBackground() and pinceau.style() != Qt.BrushStyle.NoBrush and pinceau.isOpaque()


def fond_style_opaque(widget: QWidget) -> bool:
    """La feuille de style pose à ``widget`` un fond uni OPAQUE : ``QStyleSheetStyle::polish`` met alors son pinceau au
    rôle de fond de la palette (``configurePalette``) ; une image de fond seule, un fond translucide ou aucun fond n'y
    mettent rien d'opaque."""
    pinceau = widget.palette().brush(widget.backgroundRole())
    return (widget.testAttribute(Qt.WidgetAttribute.WA_StyledBackground) and pinceau.style() == Qt.BrushStyle.SolidPattern
            and pinceau.isOpaque())


class _Opacifieur(QObject):
    """Le contenu d'une zone défilante dont la feuille de style pose un fond uni opaque est déclaré opaque
    (``WA_OpaquePaintEvent``) et son fond peint ici, avant son propre ``paintEvent`` : Qt décale alors ses pixels au
    défilement au lieu de tout repeindre, en natif comme dans le navigateur (où ``ZoneDefilante`` le laisse faire).
    ``autoFillBackground`` ne s'y prête pas : la feuille de style le retire à chaque polissage d'un widget qui a un fond
    (``QStyleSheetStyle::polish``, qstylesheetstyle.cpp:2952). Le fond est relu à chaque polissage, changement de style
    ou de palette (feuille de style reposée, thème) : redevenu translucide ou absent, l'attribut est retiré et le
    contenu peint comme avant ; le fond peint est celui du style courant, jamais un fond retenu. Un
    ``WA_OpaquePaintEvent`` posé par l'application elle-même n'est ni retiré ni repeint."""

    RELIRE = (QEvent.Type.Polish, QEvent.Type.StyleChange, QEvent.Type.PaletteChange)

    def __init__(self, parent):
        super().__init__(parent)
        self.contenus = set()  # ceux dont l'attribut est posé ici

    def suivre(self, contenu):
        contenu.installEventFilter(self)
        self.relire(contenu)

    def lacher(self, contenu):
        contenu.removeEventFilter(self)
        if contenu in self.contenus:
            self.contenus.discard(contenu)
            contenu.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)

    def relire(self, contenu):
        a_moi = contenu in self.contenus
        if not a_moi and contenu.testAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent):
            return  # l'application l'a posé : il peint lui-même son fond
        if fond_style_opaque(contenu) != a_moi:
            (self.contenus.discard, self.contenus.add)[not a_moi](contenu)
            contenu.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, not a_moi)
            contenu.update()

    def eventFilter(self, objet, evenement):
        if evenement.type() in self.RELIRE:
            self.relire(objet)
        elif evenement.type() == QEvent.Type.Paint and objet in self.contenus:
            option = QStyleOption()
            option.initFrom(objet)
            peintre = QPainter(objet)
            peintre.setClipRegion(evenement.region())
            objet.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, peintre, objet)
            peintre.end()
        return False


def _salir(widget, rect):
    """``rect`` à repeindre dans ``widget`` ET dans chaque descendant qu'il touche. Qt retire de la région d'un widget
    ses enfants opaques (``autoFillBackground`` : l'en-tête d'un QTableWidget) sans la leur transmettre, ce qui suppose
    leurs pixels intacts ; ici ils ont été décalés ou effacés, et l'en-tête restait vide (vu sur l'écran réel le
    02/10/2026 sur le bac, 115 000 pixels contre ``grab()``). Seuls les enfants que touche la bande sont visités.
    ``QWidget.update`` et non ``widget.update`` : une application peut redéfinir ``update()`` sans argument (la toile
    d'arbre de SmartTeacher y refait sa disposition), et l'appel par la bande levait TypeError à chaque défilement."""
    QWidget.update(widget, rect)
    for enfant in widget.children():
        if isinstance(enfant, QWidget) and not enfant.isWindow() and enfant.isVisible():
            zone = rect.intersected(enfant.geometry())
            if not zone.isEmpty():
                _salir(enfant, zone.translated(-enfant.pos()))


class _Relais(QObject):
    """Le filtre d'application UNIQUE des zones. L'UpdateRequest va au widget de fenêtre (ou à sa QWindow, selon le
    chemin qui a demandé l'image) et les Paint à chaque widget, d'où un filtre sur toute l'application (en natif, il
    ralentissait tout : test_aide 39 s → > 5 min, d'où le navigateur seul).
    Un seul pour toutes les zones, et non un par zone : le lecteur de SmartTeacher en a une par page (218 pour un TP), et
    chaque événement traversait alors 218 filtres Python (128 600 appels pour vingt redimensionnements, mesuré le
    02/10/2026). L'image du backing store est gardée par fenêtre, puisqu'elle est la même pour toutes ses zones, et seules
    les zones qui ont un décalage en attente (``decalees``) sont visitées."""
    seul = None

    @classmethod
    def installer(cls):
        """Le filtre d'application, pour de bon : au premier pas de défilement."""
        relais = cls.seul = cls.seul or cls()
        if relais.application != "permanent":
            QApplication.instance().installEventFilter(relais)
            relais.application = "permanent"
            for fenetre in relais.fenetres:  # le filtre d'application les voit déjà
                fenetre.removeEventFilter(relais)
            relais.fenetres.clear()

    @classmethod
    def amorcer(cls, fenetre):
        """Le filtre d'application le temps de relever l'image de ``fenetre`` (widget de fenêtre), puis, jusqu'au premier
        pas, cette seule fenêtre filtrée, pour son Hide et son WinIdChange : laissé sur toute l'application dès l'affichage,
        il ralentissait de moitié la construction de fond des questions (bac à l'échelle 2, médianes sur sept passes :
        1,23 s au lieu de 0,81 ; mesuré le 02/10/2026)."""
        relais = cls.seul = cls.seul or cls()
        if relais.application is None:
            QApplication.instance().installEventFilter(relais)
            relais.application = "provisoire"
        if relais.application == "provisoire" and fenetre not in relais.fenetres:
            fenetre.installEventFilter(relais)
            relais.fenetres.add(fenetre)

    def __init__(self):
        super().__init__()
        self.application = None  # le filtre d'application : None, "provisoire" (le temps d'un relevé) ou "permanent"
        self.fenetres = set()  # les widgets de fenêtre filtrés un à un, tant que le filtre d'application ne l'est pas
        self.images = {}  # QWindow → l'image de son backing store, relevée au premier Paint qui suit une UpdateRequest
        self.attend = None  # la QWindow dont l'UpdateRequest vient de passer sans image : le Paint qui suit la donne
        self.decalees = set()

    def eventFilter(self, objet, evenement):
        t = evenement.type()
        if t == QEvent.Type.UpdateRequest:
            # celle du widget de fenêtre est la seule que Qt-WASM 6.10 envoie quand un widget est sali (QWidget.update) :
            # ne prendre que celle de la QWindow laissait chaque pas sans décalage, puis tout repeint au Paint (mesuré le
            # 02/10/2026 sur la figure du bac à l'échelle 2 : 18 à 20 ms par image au lieu de 16,7, fil occupé à 93 %)
            fenetre = objet if objet.isWindowType() else \
                objet.windowHandle() if isinstance(objet, QWidget) and objet.isWindow() else None
            if fenetre is not None:
                image = self.images.get(fenetre)
                self.attend = fenetre if image is None else None
                for zone in [z for z in self.decalees if z.window().windowHandle() is fenetre]:
                    zone._decaler_image(image)
        elif t == QEvent.Type.Paint:
            if self.attend is not None:
                if isinstance(objet, QWidget) and objet.window().windowHandle() is self.attend:
                    self.images[self.attend] = _image(objet)
                    if self.application == "provisoire":
                        QApplication.instance().removeEventFilter(self)
                        self.application = None
                self.attend = None
            for zone in list(self.decalees):  # peint sans UpdateRequest (exposition, redimensionnement) : rien n'est
                zone._poser(0)                 # décalé, tout est à repeindre
                zone.widget().update()
        elif self.attend is not None:
            self.attend = None  # autre chose qu'un Paint a suivi l'UpdateRequest : un Paint ultérieur serait un render()
        elif t in (QEvent.Type.Hide, QEvent.Type.WinIdChange) and isinstance(objet, QWidget) and objet.isWindow():
            self.images.pop(objet.windowHandle(), None)  # le backing store peut être recréé : l'image sera relevée de nouveau
        return False


def _image(widget):
    """L'image du backing store, pendant un Paint de ``widget`` : le périphérique du moteur de peinture, que PyQt6 et
    PySide6 rendent sous sa classe de base QPaintDevice (sans ``devType`` dans le navigateur : transtypé à l'aveugle,
    c'est à l'appelant de vérifier ses dimensions) ; None s'il n'est pas atteignable."""
    peintre = QPainter(widget)
    if not peintre.isActive():
        return None
    peripherique = peintre.paintEngine().paintDevice()
    peintre.end()
    if peripherique is None or isinstance(peripherique, QImage):
        return peripherique
    try:
        from PyQt6 import sip  # noqa: PLC0415 - PyQt6 seulement
        return sip.cast(peripherique, QImage)
    except ImportError:
        pass
    try:
        import shiboken6  # noqa: PLC0415 - PySide6 seulement
        return shiboken6.wrapInstance(shiboken6.getCppPointer(peripherique)[0], QImage)
    except ImportError:
        return None


def decaler_lignes(image, x, y, l, h, dy):
    """Décale de ``dy`` lignes (vers le bas si positif) le rectangle ``x, y, l, h`` de ``image`` (32 bits par pixel), en
    pixels physiques : ce qui sort du rectangle est perdu, les ``dy`` lignes qui entrent gardent ce qu'elles avaient."""
    octets = image.bits()
    if hasattr(octets, "setsize"):  # PyQt6 : un sip.voidptr sans taille ; PySide6 rend déjà un memoryview
        octets.setsize(image.sizeInBytes())
        octets = memoryview(octets)
    pas, a, n = image.bytesPerLine(), x * 4, l * 4
    if navigateur():
        _decaler_js()(octets, pas, a, n, y, h, dy)
        return
    for i in range(y + h - 1, y + dy - 1, -1) if dy > 0 else range(y, y + h + dy):
        octets[i * pas + a:i * pas + a + n] = octets[(i - dy) * pas + a:(i - dy) * pas + a + n]


_JS = None


def _decaler_js():
    """La boucle de ``decaler_lignes`` en JavaScript, compilée une fois : la vue de ``getBuffer`` est un Uint8Array sur la
    mémoire WebAssembly même (aucune copie), et ``copyWithin`` y déplace chaque ligne. En Python, une tranche de
    memoryview par ligne coûtait 2 à 4 ms par image à l'échelle 2 (1 500 lignes), mesuré le 02/10/2026."""
    global _JS
    if _JS is None:
        import js  # noqa: PLC0415 - navigateur seulement
        _JS = js.Function.new("octets", "pas", "a", "n", "y", "h", "dy", """
            const tampon = octets.getBuffer("u8");
            try {
                const d = tampon.data;
                if (dy > 0) for (let i = y + h - 1; i > y + dy - 1; i--) d.copyWithin(i * pas + a, (i - dy) * pas + a, (i - dy) * pas + a + n);
                else for (let i = y; i < y + h + dy; i++) d.copyWithin(i * pas + a, (i - dy) * pas + a, (i - dy) * pas + a + n);
            } finally {
                tampon.release();
            }""")
    return _JS
