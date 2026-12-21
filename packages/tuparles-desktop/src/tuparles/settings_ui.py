"""Réglages: a sidebar of categories, one scrollable page each.

It used to be a single flat QVBoxLayout — thirty-odd widgets, no scroll area,
`setMinimumSize(380, 480)`. The layout's natural height was well over a
thousand pixels, so as soon as the window manager capped the window Qt
compressed every row past its minimum and the word-wrapped hints printed on
top of each other. A dialog you cannot read is a dialog whose settings do not
exist, so: categories on the left, and every page inside a
`QScrollArea(widgetResizable=True)` that scrolls instead of squashing.

Paint comes from `theme.py` — scoped to these windows, never app-wide, because
the bubble and the ribbon draw themselves.

Mic: a picker over the real capture sources (see `audio.list_mics` — PipeWire
sources where there is a sound server, which is the only way a Bluetooth mic
is selectable at all, PortAudio devices otherwise), rescanned each time the
dialog opens. Stored by id, empty = system default. Languages: searchable
checklist of Whisper's 100 — empty = auto-detect, one = forced, several =
per-segment code-switching. Settings are read on the next take, no daemon
restart.
"""

import math
import threading

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tuparles import (
    model_catalog,
    model_store,
    privacy_policy,
    settings,
    telemetry,
    theme,
)
from tuparles.audio import list_mics
from tuparles.config import IS_MACOS
from tuparles.languages import LANGUAGES

_NAV_WIDTH = 196

# Honest failure lines, one per coarse reason (model_store.FailReason): the
# user always learns whether the bytes were activated. They never were.
_DOWNLOAD_FAILURES = {
    model_store.FailReason.NETWORK: "Le téléchargement a échoué (réseau). Rien n'a été activé.",
    model_store.FailReason.CHECKSUM: (
        "Les octets reçus ne correspondent pas à l'empreinte du catalogue. "
        "Rien n'a été activé, rien n'a été conservé."
    ),
    model_store.FailReason.STORAGE: "Impossible d'écrire dans models/ — vérifie l'espace disque.",
    model_store.FailReason.CANCELLED: "Téléchargement annulé — rien n'a été conservé.",
    model_store.FailReason.UNKNOWN: "Échec du téléchargement — rien n'a été activé.",
}


def _hint(text: str) -> QLabel:
    """Explanatory prose. Word-wrapped, which only behaves inside a resizable
    scroll area — a wrapped label in an over-full fixed layout is exactly what
    produced the overlapping text this dialog used to show."""
    label = QLabel(text)
    label.setObjectName("hint")
    label.setWordWrap(True)
    return label


def _field_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("fieldLabel")
    label.setWordWrap(True)
    return label


def _section(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("sectionTitle")
    return label


class PrivacyDialog(QDialog):
    """The denylist editor for the PII firewall (#107).

    Two tiers, one textarea each: BLOCK terms are masked from the stored record
    (the asymmetric, redact-by-default tier), ALERT terms are surfaced but never
    auto-redacted (the reversible, "you decide" tier). Plus the analytics
    k-floor. Operator profiles / faker / cloud-egress knobs arrive with the
    reversible LLM firewall (#105); this panel covers the deterministic core.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("TuParles · Pare-feu PII")
        self.setMinimumSize(460, 520)
        self.setStyleSheet(theme.stylesheet())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(8)

        layout.addWidget(_section("Termes à masquer"))
        layout.addWidget(
            _hint(
                "Ces termes sont <b>retirés</b> de l'historique enregistré, comme "
                "les secrets et identifiants. Idéal pour les noms de projet ou de "
                "client confidentiels. La casse et les accents sont ignorés. "
                "Un terme par ligne."
            )
        )
        self._block = QPlainTextEdit()
        self._block.setPlainText(
            privacy_policy.terms_to_text(settings.get("pii_denylist_block"))
        )
        layout.addWidget(self._block)

        layout.addWidget(_section("Termes à signaler"))
        layout.addWidget(
            _hint(
                "Ces termes sont <b>signalés</b> mais jamais masqués automatiquement "
                ": tu gardes la main. Pour ce que tu veux surveiller sans l'effacer. "
                "Un terme par ligne."
            )
        )
        self._alert = QPlainTextEdit()
        self._alert.setPlainText(
            privacy_policy.terms_to_text(settings.get("pii_denylist_alert"))
        )
        layout.addWidget(self._alert)

        layout.addWidget(_section("Plancher d'anonymat"))
        layout.addWidget(
            _hint(
                "Pour le nuage de mots : un terme dit moins de fois que ce seuil "
                "n'apparaît pas dans les analyses (1 = aucun filtre)."
            )
        )
        self._floor = QSpinBox()
        self._floor.setRange(1, 50)
        self._floor.setValue(privacy_policy.analytics_min_count())
        layout.addWidget(self._floor)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        # Named explicitly: the standard-button text is French only when a Qt
        # translation happens to be installed, and this is a French surface.
        buttons.button(QDialogButtonBox.Cancel).setText("Annuler")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _save(self) -> None:
        settings.put(
            "pii_denylist_block", privacy_policy.parse_terms(self._block.toPlainText())
        )
        settings.put(
            "pii_denylist_alert", privacy_policy.parse_terms(self._alert.toPlainText())
        )
        settings.put("pii_analytics_min_count", self._floor.value())
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("TuParles · Réglages")
        self.setMinimumSize(720, 480)
        self.resize(860, 600)
        self.setStyleSheet(theme.stylesheet())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root.addLayout(body, 1)

        self._nav = QListWidget()
        self._nav.setObjectName("nav")
        self._nav.setFixedWidth(_NAV_WIDTH)
        self._pages = QStackedWidget()
        body.addWidget(self._nav)
        body.addWidget(self._pages, 1)
        self._nav.currentRowChanged.connect(self._pages.setCurrentIndex)

        self._build_mic_page()
        self._build_language_page()
        self._build_bubble_page()
        self._build_writing_page()
        self._build_carnet_page()
        self._build_model_page()
        self._build_decode_page()
        self._build_privacy_page()
        self._build_dev_page()
        self._nav.setCurrentRow(0)

        footer = QWidget()
        footer.setObjectName("footer")
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(22, 12, 22, 12)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        # Named explicitly: the standard-button text is French only when a Qt
        # translation happens to be installed, and this is a French surface.
        buttons.button(QDialogButtonBox.Cancel).setText("Annuler")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        footer_layout.addStretch(1)
        footer_layout.addWidget(buttons)
        root.addWidget(footer)

    # ---- page scaffolding -------------------------------------------------

    def _add_page(self, icon: str, title: str) -> QVBoxLayout:
        """Register a nav entry; return the layout to fill for its page.

        The scroll area is the whole point: `widgetResizable(True)` gives the
        inner widget a definite width (so wrapped hints compute a real height)
        and lets a tall page scroll rather than compress.
        """
        inner = QWidget()
        inner.setObjectName("page")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(7)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(inner)
        self._pages.addWidget(scroll)
        self._nav.addItem(QListWidgetItem(f"{icon}   {title}"))
        return layout

    # ---- pages ------------------------------------------------------------

    def _build_mic_page(self) -> None:
        layout = self._add_page("🎤", "Micro")
        layout.addWidget(
            _hint(
                "Le micro de la dictée. « Système » suit le réglage par défaut du "
                "bureau. La liste est relue à chaque ouverture de cette fenêtre : "
                "un casque appairé après le lancement y est déjà."
            )
        )
        self._mic = QComboBox()
        self._mic.addItem("Système (par défaut)", None)
        current_mic = settings.get("input_device")
        for mic in list_mics(refresh=True):
            label = mic["label"] + ("  ·  défaut système" if mic["default"] else "")
            self._mic.addItem(label, mic["id"])
        if current_mic:
            i = self._mic.findData(current_mic)
            if i >= 0:
                self._mic.setCurrentIndex(i)
            else:  # configured mic not currently present
                self._mic.addItem(f"{current_mic}  ·  déconnecté", current_mic)
                self._mic.setCurrentIndex(self._mic.count() - 1)
        layout.addWidget(self._mic)

        layout.addWidget(_section("Repères de démarrage"))
        self._start_sound = QCheckBox("Bip au démarrage de la dictée")
        self._start_sound.setToolTip(
            "Un petit son confirme que la dictée a démarré : tu peux parler. "
            "Le repère visuel (bulle + onde) est toujours actif."
        )
        self._start_sound.setChecked(bool(settings.get("start_cue_sound")))
        layout.addWidget(self._start_sound)
        layout.addStretch(1)

    def _build_language_page(self) -> None:
        layout = self._add_page("🌍", "Langues")
        layout.addWidget(
            _hint(
                "Aucune = détection automatique. Une seule = forcée. "
                "Plusieurs = code-switching : la langue est détectée segment "
                "par segment, pour passer de l'une à l'autre en cours de phrase."
            )
        )
        self._search = QLineEdit(placeholderText="Filtrer… (nom ou code)")
        self._search.textChanged.connect(self._filter)
        layout.addWidget(self._search)

        self._list = QListWidget()
        selected = set(settings.get("languages") or [])
        # Selected first, then the crowd alphabetically.
        ordered = sorted(
            LANGUAGES.items(), key=lambda kv: (kv[0] not in selected, kv[1])
        )
        for code, name in ordered:
            item = QListWidgetItem(f"{name}  ({code})")
            item.setData(Qt.UserRole, code)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if code in selected else Qt.Unchecked)
            self._list.addItem(item)
        layout.addWidget(self._list, 1)

        clear = QPushButton("Tout décocher (auto)")
        clear.clicked.connect(self._clear_all)
        layout.addWidget(clear)

    def _build_bubble_page(self) -> None:
        layout = self._add_page("💬", "Bulle")
        layout.addWidget(_section("Écran"))
        layout.addWidget(
            _hint(
                "Sur quel écran la bulle s'affiche. « Écran principal » par défaut ; "
                "épingle-la à un moniteur précis, suis la souris ou la fenêtre "
                "active, ou affiche-la sur tous les écrans à la fois. (Appliqué à "
                "la dictée suivante.)"
            )
        )
        self._screen = QComboBox()
        self._screen.addItem("Écran principal", "primary")
        self._screen.addItem("Suivre la souris", "cursor")
        self._screen.addItem("Suivre la fenêtre active", "focus")
        self._screen.addItem("Sur tous les écrans", "all")
        for s in QApplication.screens():
            geo = s.geometry()
            self._screen.addItem(
                f"Écran : {s.name()}  ({geo.width()}×{geo.height()})", s.name()
            )
        current_screen = settings.get("bubble_screen") or "primary"
        i = self._screen.findData(current_screen)
        if i >= 0:
            self._screen.setCurrentIndex(i)
        else:  # pinned monitor not currently connected
            self._screen.addItem(f"{current_screen}  ·  déconnecté", current_screen)
            self._screen.setCurrentIndex(self._screen.count() - 1)
        layout.addWidget(self._screen)

        layout.addWidget(_section("Bandeau d'aperçu"))
        layout.addWidget(
            _hint(
                "La vue complète s'étale en <b>largeur</b> le long du bas de l'écran "
                "avant d'ajouter une ligne, pour voir toute la prise (début compris) "
                "sans une tour qui recouvre le code."
            )
        )
        layout.addWidget(_field_label("Largeur (% de l'écran, 0 = pastille de 460 px)"))
        self._ribbon_width = QSpinBox()
        self._ribbon_width.setRange(0, 100)
        self._ribbon_width.setSuffix(" %")
        # Stored as a 0..1 fraction; the spin box speaks whole percents.
        self._ribbon_width.setValue(
            round(float(settings.get("bubble_max_width")) * 100)
        )
        layout.addWidget(self._ribbon_width)

        layout.addWidget(
            _field_label(
                "Lignes (0 = grandit jusqu'au tiers de l'écran, 1 = une seule ligne)"
            )
        )
        self._ribbon_lines = QSpinBox()
        self._ribbon_lines.setRange(0, 3)
        self._ribbon_lines.setSpecialValueText("auto")
        self._ribbon_lines.setValue(int(settings.get("bubble_lines")))
        layout.addWidget(self._ribbon_lines)

        layout.addWidget(_field_label("Taille du texte (pt)"))
        self._ribbon_font = QDoubleSpinBox()
        self._ribbon_font.setRange(8.0, 24.0)
        self._ribbon_font.setSingleStep(0.5)
        self._ribbon_font.setValue(float(settings.get("bubble_font_pt")))
        layout.addWidget(self._ribbon_font)

        layout.addWidget(_section("Barre des tâches"))
        self._tray_anim = QCheckBox("Animer l'icône pendant la dictée et le décodage")
        self._tray_anim.setToolTip(
            "Au repos, l'icône reste fixe : aucune mise à jour. Pendant la dictée "
            "et le décodage, elle s'anime doucement (2 images/s). Décoche pour une "
            "icône toujours fixe, qui ne change qu'avec l'état."
        )
        self._tray_anim.setChecked(bool(settings.get("tray_animation")))
        layout.addWidget(self._tray_anim)
        layout.addStretch(1)

    def _build_writing_page(self) -> None:
        layout = self._add_page("✍️", "Écriture")
        layout.addWidget(_section("Style d'écriture"))
        layout.addWidget(
            _hint(
                "Comment la casse de ta dictée est rendue. <b>Préservé</b> respecte "
                "ce que tu dis (par défaut) ; <b>minuscules</b> met tout en bas de "
                "casse (sigles et identifiants protégés) ; <b>Phrase</b> met une "
                "majuscule en début de phrase. Réglage repris de « Comment tu "
                "parles ? »."
            )
        )
        self._casing = QComboBox()
        # Same axis the onboarding card writes — share its labels so the two
        # surfaces can never disagree about what a style is called.
        from tuparles.onboarding import AXES

        casing_axis = next(a for a in AXES if a.key == "casing_style")
        for choice in casing_axis.choices:
            self._casing.addItem(choice.label, choice.value)
        current_style = settings.get("casing_style")
        i = self._casing.findData(current_style)
        if i >= 0:
            self._casing.setCurrentIndex(i)
        layout.addWidget(self._casing)

        layout.addWidget(_section("Livraison"))
        layout.addWidget(
            _hint(
                "Par défaut, TuParles colle la dictée dans le champ qui a le focus "
                "dès le décodage terminé. Décoché, rien n'est collé : le texte "
                "reste dans le presse-papiers et tu fais Cmd+V (Ctrl+V) toi-même."
            )
        )
        self._auto_paste = QCheckBox("Coller automatiquement après la dictée")
        self._auto_paste.setChecked(settings.get("auto_paste") is not False)
        self._auto_paste.setToolTip(
            "Décoché, TuParles copie seulement la dictée dans le presse-papiers "
            "et n'envoie aucune combinaison de touches."
        )
        layout.addWidget(self._auto_paste)
        layout.addWidget(
            _hint(
                "TuParles colle via le presse-papiers, ce qui écrase ce que tu avais "
                "copié. Coché, on le sauvegarde et on le remet après le collage, "
                "uniquement s'il s'agit de texte (jamais une image ou des fichiers, "
                "qu'un retour en texte détruirait). Contrepartie : le texte dicté "
                "n'est plus laissé dans le presse-papiers pour un re-collage manuel. "
                "Sans objet quand le collage automatique est désactivé."
            )
        )
        self._clipboard_restore = QCheckBox("Préserver le presse-papiers")
        self._clipboard_restore.setChecked(bool(settings.get("clipboard_restore")))
        layout.addWidget(self._clipboard_restore)
        layout.addStretch(1)

    def _build_carnet_page(self) -> None:
        """Le Carnet: notebook folder + glass opacity + always-on-top."""
        layout = self._add_page("📓", "Carnet")
        layout.addWidget(
            _hint(
                "« Le Carnet » est le bloc-notes de TuParles : la dictée s'écrit "
                "directement dans le document, au curseur, sans presse-papiers ni "
                "collage. Chaque carnet est un simple fichier Markdown. S'ouvre "
                "depuis le menu de la barre des tâches (entrée « Carnet ») ; "
                "<b>Échap</b> le range, tout est déjà sauvegardé."
            )
        )

        layout.addWidget(_section("Dossier des carnets"))
        self._carnet_dir = QLineEdit()
        from tuparles.carnet import default_notebook_dir

        self._carnet_dir.setPlaceholderText(str(default_notebook_dir()))
        self._carnet_dir.setText(str(settings.get("notebook_dir") or ""))
        self._carnet_dir.setToolTip(
            "Dossier où sont enregistrés les carnets (.md). Vide = le dossier "
            "par défaut de TuParles ; jamais automatiquement dans un coffre Logseq."
        )
        dir_row = QHBoxLayout()
        dir_row.addWidget(self._carnet_dir, 1)
        choose = QPushButton("Choisir…")
        choose.clicked.connect(self._choose_carnet_dir)
        dir_row.addWidget(choose)
        layout.addLayout(dir_row)
        layout.addWidget(
            _hint(
                "Vide, les carnets vivent dans les données de TuParles "
                "(<code>~/.local/share/tuparles/carnet</code>). Tu peux pointer "
                "vers un dossier existant de notes Markdown : « Bloc » y sera "
                "créé au premier besoin, le reste n'est pas touché."
            )
        )

        layout.addWidget(_section("Fenêtre"))
        layout.addWidget(
            _hint(
                "Le fond vitreux reprend celui de la bulle ; le texte, lui, reste "
                "toujours opaque pour lire longtemps sans se fatiguer."
            )
        )
        layout.addWidget(_field_label("Opacité du fond (%)"))
        opacity_row = QHBoxLayout()
        self._carnet_opacity = QSlider(Qt.Horizontal)
        self._carnet_opacity.setRange(75, 100)
        try:
            opacity_value = float(settings.get("carnet_opacity"))
            if not math.isfinite(opacity_value):
                raise ValueError("non-finite carnet opacity")
            opacity_pct = round(opacity_value * 100)
        except (TypeError, ValueError, OverflowError):
            opacity_pct = 93
        self._carnet_opacity.setValue(max(75, min(100, opacity_pct)))
        self._carnet_opacity.valueChanged.connect(self._update_carnet_opacity_label)
        opacity_row.addWidget(self._carnet_opacity, 1)
        self._carnet_opacity_label = QLabel(f"{self._carnet_opacity.value()} %")
        self._carnet_opacity_label.setMinimumWidth(40)
        opacity_row.addWidget(self._carnet_opacity_label)
        layout.addLayout(opacity_row)

        self._carnet_always_on_top = QCheckBox("Toujours au-dessus des autres fenêtres")
        self._carnet_always_on_top.setToolTip(
            "Le carnet reste visible pendant que tu dictes dans une autre "
            "application. Décoche pour le laisser passer derrière."
        )
        self._carnet_always_on_top.setChecked(
            settings.get("carnet_always_on_top") is not False
        )
        layout.addWidget(self._carnet_always_on_top)
        layout.addStretch(1)

    def _choose_carnet_dir(self) -> None:
        start = self._carnet_dir.text().strip()
        if not start:
            from tuparles.carnet import default_notebook_dir

            start = str(default_notebook_dir())
        chosen = QFileDialog.getExistingDirectory(
            self, "Choisir le dossier des carnets", start
        )
        if chosen:
            self._carnet_dir.setText(chosen)

    def _update_carnet_opacity_label(self, value: int) -> None:
        self._carnet_opacity_label.setText(f"{value} %")

    def _build_model_page(self) -> None:
        """The model ladder (ported from the Android download picker).

        Two sections because the desktop has two model-consuming rungs — the
        MLX GPU rung and the whisper.cpp CPU rung — each wired to its own
        settings key (`mlx_model` / `whispercpp_model`). Downloads run on a
        worker thread (a 1.6 GB weight must not freeze the dialog) and report
        through a plain dataclass polled by a timer: the worker never touches
        a widget, the timer never leaves the GUI thread.
        """
        layout = self._add_page("🧠", "Modèle")
        self._store = model_store.default_store()
        self._dl_thread: threading.Thread | None = None
        self._dl_spec: model_catalog.ModelSpec | None = None
        self._dl_lock = threading.Lock()
        self._dl_state = None
        self._dl_replace = False
        self._dl_cancel = threading.Event()
        self._last_model_backend = "mlx"

        layout.addWidget(
            _hint(
                "Le modèle qui transforme ta voix en texte, du plus juste au "
                "plus léger. Chaque modèle se télécharge une fois : son "
                "empreinte sha256 est vérifiée <b>avant</b> l'activation — "
                "un fichier incomplet ou altéré n'est jamais utilisé. Tout "
                "reste en local, dans <code>models/</code>. Le modèle se "
                "charge au lancement : après un changement, relance TuParles."
            )
        )

        self._model_lists: dict[str, QListWidget] = {}
        self._custom_fields: dict[str, QLineEdit] = {}
        for backend, key, title, hint in (
            (
                "mlx",
                "mlx_model",
                "Modèle GPU — MLX (Apple Silicon)",
                "Le barreau GPU sur Apple Silicon (Metal). Sans copie "
                "téléchargée, l'identifiant du dépôt Hugging Face est utilisé "
                "et mlx-whisper le récupère lui-même ; la copie téléchargée "
                "ici est vérifiée puis utilisée par chemin. Sous Linux, le "
                "barreau CUDA garde son large-v3-turbo.",
            ),
            (
                "whispercpp",
                "whispercpp_model",
                "Modèle CPU — whisper.cpp",
                "Le barreau CPU. Sans copie téléchargée, le nom (base, "
                "small…) est résolu par pywhispercpp lui-même ; la copie "
                "téléchargée ici est vérifiée puis utilisée par chemin.",
            ),
        ):
            layout.addWidget(_section(title))
            layout.addWidget(_hint(hint))
            lst = QListWidget()
            current = settings.get(key)
            matched = False
            for spec in model_catalog.by_backend(backend):
                item = QListWidgetItem(self._model_item_text(spec))
                item.setData(Qt.UserRole, spec.id)
                lst.addItem(item)
                if current == spec.remote_name or (
                    current == self._store.selection_value(spec)
                ):
                    lst.setCurrentRow(lst.count() - 1)
                    self._last_model_backend = backend
                    matched = True
            lst.currentRowChanged.connect(
                lambda _row, b=backend: setattr(self, "_last_model_backend", b)
            )
            self._model_lists[backend] = lst
            layout.addWidget(lst)

            # The total override the desktop always had: an absolute path to
            # a local conversion (MLX) or weight (.bin). Non-empty, it wins
            # over the ladder selection — and the ladder buttons step aside.
            field = QLineEdit(str(current or "") if not matched else "")
            field.setPlaceholderText(
                "…ou un chemin absolu vers un modèle local (réglage avancé)"
            )
            field.setToolTip(
                "Le moteur accepte un chemin absolu : une conversion MLX "
                "(un dossier) ou un poids ggml (.bin). Le chemin gagne sur "
                "la sélection au-dessus tant qu'il est rempli."
            )
            field.textChanged.connect(self._update_model_buttons)
            self._custom_fields[backend] = field
            layout.addWidget(field)

        layout.addWidget(_section("Télécharger"))
        row = QHBoxLayout()
        self._model_download_btn = QPushButton("Télécharger et vérifier")
        self._model_download_btn.clicked.connect(self._download_selected)
        row.addWidget(self._model_download_btn)
        self._model_cancel_btn = QPushButton("Annuler le téléchargement")
        self._model_cancel_btn.clicked.connect(self._dl_cancel.set)
        self._model_cancel_btn.hide()
        row.addWidget(self._model_cancel_btn)
        self._model_delete_btn = QPushButton("Supprimer les fichiers téléchargés")
        self._model_delete_btn.clicked.connect(self._delete_selected)
        row.addWidget(self._model_delete_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self._model_progress = QProgressBar()
        self._model_progress.setRange(0, 100)
        self._model_progress.hide()
        layout.addWidget(self._model_progress)
        self._model_status = _hint("")
        self._model_status.hide()
        layout.addWidget(self._model_status)
        layout.addStretch(1)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(150)
        self._poll_timer.timeout.connect(self._poll_download)
        self._update_model_buttons()

    def _model_item_text(self, spec: model_catalog.ModelSpec) -> str:
        flags = []
        if spec.recommended:
            flags.append("recommandé")
        if self._store.is_installed(spec):
            flags.append("✓ téléchargé")
        suffix = f"  ·  {' · '.join(flags)}" if flags else ""
        return f"{spec.label}  ·  {spec.size_label}{suffix} — {spec.character}"

    def _selected_spec(self) -> model_catalog.ModelSpec | None:
        """The ladder entry the buttons act on — the last one touched. The
        custom-path override steps aside: there is nothing to download."""
        for backend in ("mlx", "whispercpp"):
            if self._custom_fields[backend].text().strip():
                return None
        lst = self._model_lists.get(self._last_model_backend)
        if lst is None or lst.currentItem() is None:
            return None
        return model_catalog.by_id(lst.currentItem().data(Qt.UserRole))

    def _update_model_buttons(self) -> None:
        spec = self._selected_spec()
        if spec is None or self._dl_thread is not None:
            self._model_download_btn.setEnabled(False)
            self._model_delete_btn.setEnabled(False)
            return
        self._model_download_btn.setEnabled(not self._store.is_installed(spec))
        self._model_delete_btn.setEnabled(self._store.is_installed(spec))

    def _download_selected(self) -> None:
        spec = self._selected_spec()
        if spec is None or self._dl_thread is not None:
            return
        if self._store.is_installed(spec):
            self._model_status.setText("Déjà téléchargé et vérifié.")
            self._model_status.show()
            return
        self._dl_spec = spec
        self._dl_cancel.clear()
        self._dl_thread = threading.Thread(
            target=self._download_worker, args=(spec,), daemon=True
        )
        self._dl_thread.start()
        self._update_model_buttons()
        self._model_cancel_btn.show()
        self._model_progress.setValue(0)
        self._model_progress.show()
        self._model_status.setText("Téléchargement…")
        self._model_status.show()
        self._poll_timer.start()

    def _download_worker(self, spec: model_catalog.ModelSpec) -> None:
        def report(s) -> None:
            with self._dl_lock:
                self._dl_state = s

        model_store.download(
            spec,
            self._store,
            progress=report,
            cancel=self._dl_cancel.is_set,
            replace=self._dl_replace,
        )

    def _poll_download(self) -> None:
        with self._dl_lock:
            state = self._dl_state
        if state is not None:
            self._model_progress.setValue(round(state.fraction * 100))
            if state.phase is model_store.Phase.VERIFYING:
                self._model_status.setText("Vérification de l'empreinte sha256…")
        if self._dl_thread is not None and self._dl_thread.is_alive():
            return
        self._poll_timer.stop()
        self._dl_thread = None
        self._update_model_buttons()
        self._model_cancel_btn.hide()
        self._model_progress.hide()
        self._refresh_model_rows()
        if state is not None:
            if state.ok:
                self._model_status.setText(
                    f"{self._dl_spec.label} téléchargé, empreinte vérifiée. "
                    "Relance TuParles pour l'activer."
                )
            elif state.reason is model_store.FailReason.CONFLICT:
                answer = QMessageBox.question(
                    self,
                    "Fichier déjà présent",
                    "Un fichier existe déjà à cet emplacement. Supprimer "
                    "l'ancien et le remplacer ? (Le nouveau ne prendra la "
                    "place qu'une fois son empreinte vérifiée.)",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer == QMessageBox.Yes:
                    self._dl_replace = True
                    self._model_status.hide()
                    self._download_selected()
                    return
                self._model_status.setText(
                    "Rien n'a été modifié : le fichier existant est conservé."
                )
                self._model_status.show()
            else:
                self._model_status.setText(
                    _DOWNLOAD_FAILURES.get(state.reason, "Échec du téléchargement.")
                )
            self._model_status.show()
        self._dl_replace = False

    def _delete_selected(self) -> None:
        spec = self._selected_spec()
        if spec is None:
            return
        confirm = QMessageBox.question(
            self,
            "Supprimer le modèle",
            f"Supprimer les fichiers téléchargés de {spec.label} "
            f"({spec.size_label}) du disque ?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm == QMessageBox.Yes:
            self._store.delete(spec)
            self._refresh_model_rows()
            self._update_model_buttons()
            self._model_status.setText("Fichiers supprimés.")
            self._model_status.show()

    def _refresh_model_rows(self) -> None:
        for backend, lst in self._model_lists.items():
            current = lst.currentItem()
            current_id = current.data(Qt.UserRole) if current else None
            lst.clear()
            for spec in model_catalog.by_backend(backend):
                item = QListWidgetItem(self._model_item_text(spec))
                item.setData(Qt.UserRole, spec.id)
                lst.addItem(item)
                if spec.id == current_id:
                    lst.setCurrentRow(lst.count() - 1)

    def _build_decode_page(self) -> None:
        layout = self._add_page("⚡", "Décodage")
        layout.addWidget(
            _hint(
                "Comment la parole est transformée en texte. Tout tourne en local ; "
                "ces réglages arbitrent vitesse, qualité et charge machine."
            )
        )

        layout.addWidget(_section("Silicium"))
        layout.addWidget(
            _hint(
                "Quand quelqu'un d'autre veut la carte (entraînement d'un modèle, "
                "jeu, rendu), la dictée peut tourner sur le CPU et ne réserver "
                "<b>aucune VRAM</b> : le moteur CUDA n'est alors même pas construit. "
                "Plus lent, et le CPU ne suit pas le code-switching segment par "
                "segment (le GPU reste le plafond de qualité). S'applique à la prise "
                "suivante, sans redémarrer : les ~2,3 Go du modèle sont rendus "
                "aussitôt. Coché avant le lancement, TuParles ne touche pas la "
                "carte du tout."
            )
        )
        self._prefer_cpu = QCheckBox("Préférer le CPU (laisser le GPU libre)")
        self._prefer_cpu.setToolTip(
            "Décoche pour reprendre le GPU dès la prise suivante. Si le GPU a "
            "réellement lâché en cours de session, on reste sur CPU : la "
            "préférence ne ressuscite pas une carte morte."
        )
        self._prefer_cpu.setChecked(bool(settings.get("prefer_cpu")))
        layout.addWidget(self._prefer_cpu)

        self._battery_aware = QCheckBox("Économiser la batterie (CPU sur batterie)")
        self._battery_aware.setToolTip(
            "Sur batterie, la dictée tourne sur le CPU et la carte reste éteinte ; "
            "sur secteur, retour au GPU. Vérifié à chaque prise, sans redémarrer. "
            "Sans batterie (poste fixe), rien ne change. Décoche pour garder le "
            "GPU même sur batterie."
        )
        self._battery_aware.setChecked(bool(settings.get("battery_aware")))
        layout.addWidget(self._battery_aware)

        layout.addWidget(_section("Aperçu en direct"))
        self._cpu_partials = QCheckBox("Aperçu en direct sur CPU")
        self._cpu_partials.setToolTip(
            "Affiche le texte au fil de la parole même sans GPU, via un petit "
            "modèle CPU (téléchargé une fois). Décoche sur une machine peu "
            "puissante : la bulle garde alors l'onde sonore. (Le GPU n'est pas "
            "concerné : il a toujours l'aperçu.)"
        )
        self._cpu_partials.setChecked(bool(settings.get("cpu_partials_enabled")))
        layout.addWidget(self._cpu_partials)

        self._incremental_mlx = None
        if IS_MACOS:
            self._incremental_mlx = QCheckBox(
                "Décodage incrémental sur Mac (expérimental)"
            )
            self._incremental_mlx.setToolTip(
                "Avec le moteur MLX, décode séparément certains passages "
                "délimités par des pauses, avec les mêmes réglages que la "
                "transcription finale, pour gagner du temps à l’arrêt."
            )
            self._incremental_mlx.setChecked(bool(settings.get("incremental_mlx")))
            layout.addWidget(self._incremental_mlx)

        self._backend_toast = QCheckBox("Prévenir au passage GPU → CPU")
        self._backend_toast.setToolTip(
            "Si le GPU lâche en cours de session, une note te le dit une fois "
            "(« Passé sur CPU, un peu plus lent »). Les barres passent de vert "
            "à bleu de toute façon ; ceci explique pourquoi."
        )
        self._backend_toast.setChecked(bool(settings.get("backend_toast")))
        layout.addWidget(self._backend_toast)

        self._mic_watch = QCheckBox("Signaler un micro muet")
        self._mic_watch.setToolTip(
            "Quand une prise revient vide et que le son est du silence pur, "
            "la bulle dit « Micro muet » (au lieu de « Je n'ai pas bien saisi ») "
            "et le journal liste les remèdes : mute, volume, profil de la carte "
            "son. `tuparles doctor --listen` fait le même test à la demande."
        )
        self._mic_watch.setChecked(bool(settings.get("mic_watch")))
        layout.addWidget(self._mic_watch)

        layout.addWidget(_section("Audio avant décodage"))
        self._trim_silence = QCheckBox("Couper les silences en début/fin de prise")
        self._trim_silence.setToolTip(
            "Retire le silence avant le premier mot et après le dernier, pour "
            "décoder plus vite, surtout sans GPU où chaque seconde muette est "
            "décodée pour rien. Prudent : garde une marge (0,2 s au début, 0,4 s "
            "à la fin), ne touche jamais aux pauses internes, et conserve la prise "
            "entière au moindre doute (résultat trop court ou trop rogné)."
        )
        self._trim_silence.setChecked(bool(settings.get("trim_silence")))
        layout.addWidget(self._trim_silence)

        self._speech_leveler = QCheckBox("Égaliser le niveau de la voix")
        self._speech_leveler.setToolTip(
            "Compense une voix basse même quand un bruit fort (clac de clavier, "
            "souffle) fausserait la normalisation classique : le niveau est "
            "égalisé image par image avant chaque décodage, aperçus comme "
            "transcription finale. Vérifié sur les prises réelles : aucun effet "
            "sur les prises normales, nette amélioration sur les prises faibles."
        )
        self._speech_leveler.setChecked(bool(settings.get("speech_leveler")))
        layout.addWidget(self._speech_leveler)

        self._far_field_gain = QCheckBox("Micro lointain (gain automatique)")
        self._far_field_gain.setToolTip(
            "Expérimental : remonte le niveau des micros lointains (salle de "
            "réunion). Désactivé par défaut tant qu'il n'est pas validé sur des "
            "enregistrements réels."
        )
        self._far_field_gain.setChecked(bool(settings.get("far_field_gain")))
        layout.addWidget(self._far_field_gain)

        layout.addWidget(_section("Rattrapage"))
        self._quiet_rescue = QCheckBox("Rattraper les prises parlées trop bas")
        self._quiet_rescue.setToolTip(
            "Quand la transcription finale perd des morceaux que l'aperçu en "
            "direct avait pourtant captés (voix basse + un clac de clavier qui "
            "fausse la normalisation), redécode automatiquement une copie au "
            "niveau corrigé et garde le résultat le plus complet. Se déclenche "
            "rarement, ne rend jamais une prise pire."
        )
        self._quiet_rescue.setChecked(bool(settings.get("quiet_rescue")))
        layout.addWidget(self._quiet_rescue)
        layout.addStretch(1)

    def _build_privacy_page(self) -> None:
        layout = self._add_page("🔒", "Vie privée")
        layout.addWidget(_section("Suivi d'usage"))
        layout.addWidget(
            _hint(
                "Le suivi d'usage est <b>100 % local</b> : il sert à voir quelles "
                "fonctions tu utilises vraiment, et ne quitte jamais ta machine. "
                "Décoche pour tout désactiver."
            )
        )
        self._telemetry = QCheckBox("Suivi d'usage local")
        self._telemetry.setChecked(telemetry.enabled())
        layout.addWidget(self._telemetry)
        forget = QPushButton("Effacer mes statistiques d'usage")
        forget.clicked.connect(self._forget_telemetry)
        layout.addWidget(forget)

        layout.addWidget(_section("Pare-feu PII"))
        layout.addWidget(
            _hint(
                "Le <b>pare-feu PII</b> masque les secrets et identifiants vérifiés "
                "(IBAN, n° de sécu, carte, clés d'API) <b>avant l'enregistrement</b> "
                "dans l'historique. Le texte dicté est toujours collé tel quel : "
                "seule la <i>copie conservée</i> est nettoyée. Attention, c'est "
                "<b>irréversible</b> : la donnée masquée n'est pas gardée."
            )
        )
        self._redact = QCheckBox("Masquer les PII dans l'historique")
        self._redact.setChecked(bool(settings.get("pii_redact_history")))
        layout.addWidget(self._redact)
        denylist_btn = QPushButton("Termes à masquer / signaler…")
        denylist_btn.clicked.connect(self._open_privacy)
        layout.addWidget(denylist_btn)
        layout.addStretch(1)

    def _build_dev_page(self) -> None:
        layout = self._add_page("🛠", "Dev")
        layout.addWidget(
            _hint(
                "Le <b>mode dev</b> enregistre l'<b>audio brut non masqué</b> de "
                "chaque dictée sur le disque (local, jamais synchronisé) pour rejouer "
                "un correctif. C'est ta <b>voix réelle</b>, pas le texte nettoyé. "
                "Laisse décoché sauf si tu déboggues. Quand c'est actif, un point "
                "rouge reste affiché dans la barre des tâches."
            )
        )
        self._dev_recording = QCheckBox("Mode dev (enregistrer l'audio brut)")
        self._dev_recording.setToolTip(
            "Enregistre ta voix non masquée localement (takes/<id>.wav), pour "
            "rejouer un correctif. La variable TUPARLES_DEV reste prioritaire."
        )
        # Reflect the EFFECTIVE state (env override may force it on/off), but the
        # checkbox writes only the setting — the env var is the dev's own lever.
        from tuparles import takes

        self._dev_recording.setChecked(takes.dev_recording_enabled())
        layout.addWidget(self._dev_recording)

        layout.addWidget(_section("Diagnostic de la dictée"))
        layout.addWidget(
            _hint(
                "Teste ce que cette machine autorise réellement (presse-papiers, "
                "envoi du collage, autorisations macOS, outils système) et nomme "
                "chaque blocage avec son correctif. Relance-le après avoir changé "
                "une autorisation."
            )
        )
        self._diag_label = _hint("…")
        layout.addWidget(self._diag_label)
        diag_row = QHBoxLayout()
        self._diag_recheck = QPushButton("Revérifier")
        self._diag_recheck.clicked.connect(self._refresh_diagnostics)
        diag_row.addWidget(self._diag_recheck)
        if IS_MACOS:
            self._diag_ask = QPushButton("Demander les autorisations…")
            self._diag_ask.clicked.connect(self._request_permissions)
            diag_row.addWidget(self._diag_ask)
        self._diag_copy = QPushButton("Copier le rapport")
        self._diag_copy.clicked.connect(self._copy_diagnostics)
        diag_row.addWidget(self._diag_copy)
        diag_row.addStretch(1)
        layout.addLayout(diag_row)
        self._last_diag = ""
        self._refresh_diagnostics()
        layout.addStretch(1)

    # ---- live diagnostics (Dev page) --------------------------------------

    def _refresh_diagnostics(self) -> None:
        from tuparles import capability, readiness

        caps = capability.probe()
        issues = readiness.check(caps=caps)
        if issues:
            body = "<br>".join(
                f"✗ <b>{issue.summary}</b><br>{issue.fix}" for issue in issues
            )
        else:
            paste = caps.chain("paste")
            resolved = paste.resolved if paste is not None else "?"
            body = f"✓ Prêt — collage = {resolved}"
        self._diag_label.setText(body)
        self._last_diag = (
            caps.report(verbose=True) + "\nreadiness: " + readiness.describe(issues)
        )

    def _request_permissions(self) -> None:
        from tuparles import permissions

        missing = permissions.request_macos_permissions()
        for label in missing:
            pane = permissions.GRANT_PANES.get(label)
            if pane is not None:
                QDesktopServices.openUrl(QUrl(pane))
                break
        self._refresh_diagnostics()

    def _copy_diagnostics(self) -> None:
        QApplication.clipboard().setText(self._last_diag)

    # ---- behaviour --------------------------------------------------------

    def _filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for i in range(self._list.count()):
            item = self._list.item(i)
            item.setHidden(needle not in item.text().casefold())

    def _clear_all(self) -> None:
        for i in range(self._list.count()):
            self._list.item(i).setCheckState(Qt.Unchecked)

    def _open_privacy(self) -> None:
        PrivacyDialog(self).exec()

    def _forget_telemetry(self) -> None:
        """Wipe the local usage log — irreversible, so confirm first."""
        confirm = QMessageBox.question(
            self,
            "Effacer les statistiques",
            "Effacer définitivement tes statistiques d'usage locales ?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirm == QMessageBox.Yes:
            removed = telemetry.clear()
            QMessageBox.information(
                self, "Effacé", f"{removed} évènement(s) supprimé(s)."
            )

    def _save(self) -> None:
        # The two model keys: a filled custom path wins (total override),
        # else the selected ladder entry — its verified local path when the
        # copy is on disk, its remote name (HF repo id / whisper.cpp name)
        # when not, matching what the engine resolves today.
        for backend, key in (("mlx", "mlx_model"), ("whispercpp", "whispercpp_model")):
            custom = self._custom_fields[backend].text().strip()
            if custom:
                settings.put(key, custom)
                continue
            item = self._model_lists[backend].currentItem()
            spec = model_catalog.by_id(item.data(Qt.UserRole)) if item else None
            if spec is not None:
                value = (
                    self._store.selection_value(spec)
                    if self._store.is_installed(spec)
                    else spec.remote_name
                )
                settings.put(key, value)
        codes = [
            self._list.item(i).data(Qt.UserRole)
            for i in range(self._list.count())
            if self._list.item(i).checkState() == Qt.Checked
        ]
        settings.put("languages", codes)
        settings.put("input_device", self._mic.currentData())
        settings.put("casing_style", self._casing.currentData())
        settings.put("start_cue_sound", self._start_sound.isChecked())
        settings.put("tray_animation", self._tray_anim.isChecked())
        settings.put("prefer_cpu", self._prefer_cpu.isChecked())
        settings.put("battery_aware", self._battery_aware.isChecked())
        settings.put("cpu_partials_enabled", self._cpu_partials.isChecked())
        if self._incremental_mlx is not None:
            settings.put("incremental_mlx", self._incremental_mlx.isChecked())
        settings.put("backend_toast", self._backend_toast.isChecked())
        settings.put("mic_watch", self._mic_watch.isChecked())
        settings.put("trim_silence", self._trim_silence.isChecked())
        settings.put("quiet_rescue", self._quiet_rescue.isChecked())
        settings.put("speech_leveler", self._speech_leveler.isChecked())
        settings.put("far_field_gain", self._far_field_gain.isChecked())
        settings.put("auto_paste", self._auto_paste.isChecked())
        settings.put("clipboard_restore", self._clipboard_restore.isChecked())
        settings.put("bubble_screen", self._screen.currentData())
        settings.put("bubble_max_width", self._ribbon_width.value() / 100)
        settings.put("bubble_lines", self._ribbon_lines.value())
        settings.put("bubble_font_pt", self._ribbon_font.value())
        settings.put("notebook_dir", self._carnet_dir.text().strip())
        settings.put("carnet_opacity", self._carnet_opacity.value() / 100)
        settings.put("carnet_always_on_top", self._carnet_always_on_top.isChecked())
        telemetry.set_enabled(self._telemetry.isChecked())
        settings.put("pii_redact_history", self._redact.isChecked())
        settings.put("dev_recording", self._dev_recording.isChecked())
        self.accept()
