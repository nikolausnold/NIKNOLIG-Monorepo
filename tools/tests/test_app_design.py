import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ANDROID = "{http://schemas.android.com/apk/res/android}"
APPS = ("niknolig", "niknolig-defense")


class DownloadPageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


def resources(app):
    return ROOT / "apps" / app / "src/main/res"


def values(app, filename):
    return {
        element.attrib["name"]: element.text
        for element in ET.parse(resources(app) / "values" / filename).getroot()
    }


def resolve_color(colors, name):
    value = colors[name]
    while value.startswith("@color/"):
        value = colors[value.removeprefix("@color/")]
    return value


def luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return sum(channel * weight for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast(first, second):
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class AppDesignTests(unittest.TestCase):
    def test_android_resource_names_are_unique_per_locale(self):
        resource_tags = {"bool", "color", "dimen", "integer", "plurals", "string", "string-array", "style"}
        for app in APPS:
            for locale in ("values", "values-en"):
                directory = resources(app) / locale
                names = {}
                for path in directory.glob("*.xml"):
                    for item in ET.parse(path).getroot():
                        key = (item.tag, item.get("name"))
                        if item.tag not in resource_tags or key[1] is None:
                            continue
                        with self.subTest(app=app, locale=locale, resource=key):
                            self.assertNotIn(key, names, f"{path.name} duplicates {names.get(key)}")
                        names[key] = path.name

    def test_product_palettes_and_panel_geometry_are_distinct(self):
        expected = {
            "niknolig": ("#101A14", "#1B2A20", "#C8F169", "20dp", "24dp"),
            "niknolig-defense": ("#10151D", "#192330", "#72C7F5", "4dp", "4dp"),
        }
        for app, (background, surface, accent, panel_radius, button_radius) in expected.items():
            with self.subTest(app=app):
                colors = values(app, "colors.xml")
                dimensions = values(app, "dimens.xml")
                self.assertEqual(background, colors["dark_background"])
                self.assertEqual(surface, colors["dark_surface"])
                self.assertEqual(accent, colors["brand_accent"])
                self.assertEqual(panel_radius, dimensions["panel_radius"])
                self.assertEqual(button_radius, dimensions["button_radius"])
                card = ET.parse(resources(app) / "drawable/card_surface.xml").getroot()
                self.assertEqual("@color/dark_surface", card.find("solid").get(ANDROID + "color"))
                self.assertEqual("@dimen/panel_radius", card.find("corners").get(ANDROID + "radius"))
                buttons = ET.parse(resources(app) / "drawable/button_surface.xml").getroot()
                button_states = list(buttons)
                self.assertEqual("false", button_states[0].get(ANDROID + "state_enabled"))
                for button_state in button_states:
                    shape = button_state.find("shape")
                    expected_fill = (
                        "@color/dark_surface"
                        if button_state is button_states[0]
                        else "@color/brand_accent"
                    )
                    self.assertEqual(expected_fill, shape.find("solid").get(ANDROID + "color"))
                    self.assertEqual("@dimen/button_radius", shape.find("corners").get(ANDROID + "radius"))

    def test_brand_marks_and_assistance_motifs_are_product_local(self):
        for name in ("niknolig_mark", "support_avatar"):
            personal = ET.parse(resources("niknolig") / "drawable" / f"{name}.xml").getroot()
            defense = ET.parse(resources("niknolig-defense") / "drawable" / f"{name}.xml").getroot()
            with self.subTest(drawable=name):
                self.assertNotEqual(ET.tostring(personal), ET.tostring(defense))
                for vector in (personal, defense):
                    self.assertEqual("vector", vector.tag)
                    self.assertEqual(vector.get(ANDROID + "viewportWidth"), vector.get(ANDROID + "viewportHeight"))
                    self.assertTrue(any(
                        path.get(ANDROID + "strokeColor") == "@color/brand_accent"
                        for path in vector.iter("path")
                    ))
        personal_mark = ET.parse(resources("niknolig") / "drawable/niknolig_mark.xml")
        defense_mark = ET.parse(resources("niknolig-defense") / "drawable/niknolig_mark.xml")
        self.assertTrue(any(group.get(ANDROID + "rotation") for group in personal_mark.iter("group")))
        self.assertFalse(any(group.get(ANDROID + "rotation") for group in defense_mark.iter("group")))
        self.assertTrue(any(
            path.get(ANDROID + "strokeLineJoin") == "miter"
            for path in defense_mark.iter("path")
        ))

    def test_semantic_text_pairs_meet_wcag_aa_normal_text_contrast(self):
        for app in APPS:
            colors = values(app, "colors.xml")
            pairs = [
                (foreground, background)
                for foreground in ("text_primary", "text_secondary", "brand_accent")
                for background in ("dark_background", "dark_surface")
            ] + [("on_accent", "brand_accent")]
            for foreground, background in pairs:
                with self.subTest(app=app, foreground=foreground, background=background):
                    self.assertGreaterEqual(
                        contrast(resolve_color(colors, foreground), resolve_color(colors, background)),
                        4.5,
                    )

    def test_theme_buttons_have_accessible_wrapping_and_dark_accent_text(self):
        for app in APPS:
            with self.subTest(app=app):
                styles = {
                    style.get("name"): {item.get("name"): item.text for item in style}
                    for style in ET.parse(resources(app) / "values/themes.xml").getroot()
                }
                style_name = styles["Theme.Niknolig"]["android:buttonStyle"].removeprefix("@style/")
                button = styles[style_name]
                self.assertEqual("@drawable/button_surface", button["android:background"])
                self.assertEqual("@color/button_text", button["android:textColor"])
                self.assertEqual("false", button["android:textAllCaps"])
                self.assertEqual("false", button["android:singleLine"])
                self.assertEqual("@null", button["android:stateListAnimator"])
                height = button["android:minHeight"]
                if height.startswith("@dimen/"):
                    height = values(app, "dimens.xml")[height.removeprefix("@dimen/")]
                self.assertTrue(height.endswith("dp"))
                self.assertGreaterEqual(float(height.removesuffix("dp")), 48)

    def test_button_text_colors_match_enabled_and_disabled_backgrounds(self):
        for app in APPS:
            with self.subTest(app=app):
                button_text = ET.parse(resources(app) / "color/button_text.xml").getroot()
                states = list(button_text)
                self.assertEqual("false", states[0].get(ANDROID + "state_enabled"))
                self.assertEqual("@color/text_secondary", states[0].get(ANDROID + "color"))
                self.assertEqual("@color/on_accent", states[1].get(ANDROID + "color"))
                colors = values(app, "colors.xml")
                self.assertGreaterEqual(
                    contrast(
                        resolve_color(colors, "text_secondary"),
                        resolve_color(colors, "dark_surface"),
                    ),
                    4.5,
                )
                self.assertGreaterEqual(
                    contrast(
                        resolve_color(colors, "on_accent"),
                        resolve_color(colors, "brand_accent"),
                    ),
                    4.5,
                )

    def test_layout_buttons_do_not_override_accessible_theme_constraints(self):
        for app in APPS:
            for layout in (resources(app) / "layout").glob("*.xml"):
                for button in ET.parse(layout).iter("Button"):
                    with self.subTest(app=app, layout=layout.name, button=button.get(ANDROID + "id")):
                        self.assertEqual("wrap_content", button.get(ANDROID + "layout_height"))
                        self.assertNotEqual("true", button.get(ANDROID + "singleLine"))
                        self.assertIsNone(button.get(ANDROID + "maxLines"))
                        self.assertIsNone(button.get(ANDROID + "background"))
                        self.assertIsNone(button.get(ANDROID + "textColor"))

    def test_private_preferences_are_excluded_from_backup_and_device_transfer(self):
        for app in APPS:
            rules = ET.parse(resources(app) / "xml/data_extraction_rules.xml").getroot()
            for section in ("cloud-backup", "device-transfer"):
                with self.subTest(app=app, section=section):
                    exclusions = rules.find(section).findall("exclude")
                    self.assertIn(
                        ("sharedpref", "."),
                        {
                            (exclude.get("domain"), exclude.get("path"))
                            for exclude in exclusions
                        },
                    )

    def test_landing_titles_preserve_personal_and_defense_identities(self):
        personal = ET.parse(resources("niknolig") / "layout/activity_main.xml")
        defense = ET.parse(resources("niknolig-defense") / "layout/activity_main.xml")
        personal_titles = [view.get(ANDROID + "text") for view in personal.iter("TextView")]
        defense_titles = [view.get(ANDROID + "text") for view in defense.iter("TextView")]
        self.assertIn("@string/assistant_name", personal_titles)
        self.assertIn("@string/brand_name", personal_titles)
        self.assertIn("@string/brand_name", defense_titles)
        self.assertNotIn("@string/assistant_name", defense_titles)
        brand_title = next(
            view for view in defense.iter("TextView")
            if view.get(ANDROID + "text") == "@string/brand_name"
        )
        self.assertEqual("true", brand_title.get(ANDROID + "accessibilityHeading"))
        self.assertEqual("1", brand_title.get(ANDROID + "layout_weight"))
        self.assertIn("@string/assistant_description", defense_titles)

    def test_landing_support_precedes_system_status_and_profile(self):
        for app in APPS:
            views = list(ET.parse(resources(app) / "layout/activity_main.xml").iter())
            with self.subTest(app=app):
                support = next(
                    index for index, view in enumerate(views)
                    if view.get(ANDROID + "id") == "@+id/support_contact_button"
                )
                status = next(
                    index for index, view in enumerate(views)
                    if view.get(ANDROID + "text") == "@string/system_status_heading"
                )
                profile = next(
                    index for index, view in enumerate(views)
                    if view.get(ANDROID + "id") == "@+id/learning_profile_button"
                )
                self.assertLess(support, status)
                self.assertLess(support, profile)

    def test_support_entry_describes_available_help_in_both_android_locales(self):
        for app in APPS:
            for locale in ("values", "values-en"):
                with self.subTest(app=app, locale=locale):
                    strings = {
                        element.attrib["name"]: element.text
                        for element in ET.parse(
                            resources(app) / locale / "strings.xml"
                        ).getroot()
                    }
                    self.assertIn("offline", strings["support_description"].lower())
                    self.assertIn("support", strings["support_contact_button"].lower())
                    self.assertNotIn("KI-Support", strings["support_contact_button"])
                    self.assertNotIn("AI support", strings["support_contact_button"])

    def test_defense_emergency_notice_is_prominent_and_truthful_on_all_platforms(self):
        layout = ET.parse(resources("niknolig-defense") / "layout/activity_main.xml")
        views = list(layout.iter())
        heading = next(
            index for index, view in enumerate(views)
            if view.get(ANDROID + "text") == "@string/defense_emergency_heading"
        )
        notice = next(
            index for index, view in enumerate(views)
            if view.get(ANDROID + "text") == "@string/defense_emergency_notice"
        )
        support = next(
            index for index, view in enumerate(views)
            if view.get(ANDROID + "id") == "@+id/support_contact_button"
        )
        self.assertLess(heading, notice)
        self.assertLess(notice, support)
        german = values("niknolig-defense", "strings.xml")["defense_emergency_notice"]
        english = {
            element.attrib["name"]: element.text
            for element in ET.parse(
                resources("niknolig-defense") / "values-en/strings.xml"
            ).getroot()
        }["defense_emergency_notice"]
        self.assertIn("örtlichen Rettungsdienste", german)
        self.assertIn("ersetzt keinen örtlichen Notruf", german)
        self.assertIn("local emergency services", english)
        self.assertIn("does not replace", english)
        ios = (ROOT / "apps/ios/NIKNOLIGDefenseApp.swift").read_text()
        self.assertIn('Section("Wichtig bei akuter Gefahr")', ios)
        self.assertIn("örtlichen Rettungsdienste", ios)

    def test_ios_health_messages_distinguish_failure_states_without_claiming_features(self):
        for source in (
            ROOT / "apps/ios/NIKNOLIGApp.swift",
            ROOT / "apps/ios/NIKNOLIGDefenseApp.swift",
        ):
            text = source.read_text()
            with self.subTest(source=source.name):
                for state in ("timedOut", "networkError", "httpError", "invalidResponse"):
                    self.assertIn(f"case {state}", text)
                    self.assertIn(f"case .{state}", text)
                self.assertIn("Das bestätigt weder KI- noch Produktfunktionen.", text)

    def test_ios_ai_subscription_is_sold_only_after_server_verification_is_ready(self):
        source = (ROOT / "modules/billing/ios/StoreBilling.swift").read_text()
        buy = source.split("    func buy(_ product: Product) async {", 1)[1].split(
            "    private func checkPurchaseEligibility", 1
        )[0]
        self.assertIn("isAgreedSubscriptionPrice(product)", buy)
        self.assertLess(buy.index("isAgreedSubscriptionPrice"), buy.index("product.purchase("))
        self.assertLess(buy.index("checkPurchaseEligibility"), buy.index("product.purchase("))
        eligibility = source.split("    private func checkPurchaseEligibility", 1)[1].split(
            "    // Finishes the StoreKit transaction", 1
        )[0]
        self.assertIn("appleVerificationReady", eligibility)
        self.assertIn("blocksNewPurchase", eligibility)
        self.assertIn('product.price == Decimal(string: "4.99")', source)
        self.assertIn('currencyCode == "EUR"', source)
        self.assertIn("transaction.finish()", source)
        ai_section = source.split("    private var aiSection: some View {", 1)[1].split(
            "    private func subscriptionStatus", 1
        )[0]
        self.assertIn("billing.canOfferSubscription", ai_section)
        self.assertIn("billing.buy(product)", ai_section)
        self.assertIn("AIChatView(", ai_section)
        self.assertIn("billing.restore()", ai_section)
        self.assertIn("billing.subscription?.manageUrl", ai_section)
        self.assertNotIn("nicht verfügbar", source.split("    func buy(", 1)[1].split("checkPurchaseEligibility", 1)[0])
        self.assertIn("billing.buy(product)", source.split("    private var defenseSection:", 1)[1].split(
            "    private func defenseStatus", 1
        )[0])
        project = (ROOT / "apps/ios/NIKNOLIG.xcodeproj/project.pbxproj").read_text()
        for target in ("NIKNOLIG", "Defense"):
            self.assertIn(f"StoreBilling.swift in {target} Sources", project)
            self.assertIn(f"AIChat.swift in {target} Sources", project)

    def test_ios_chat_uses_authenticated_backend_endpoints(self):
        chat = (ROOT / "modules/billing/ios/AIChat.swift").read_text()
        for path in ("/v1/chat/messages", "/v1/chat/conversations", "/v1/chat/usage"):
            self.assertIn(path, chat)
        self.assertIn('"Bearer \\(token)"', chat)
        self.assertIn("clientMessageId", chat)

    def test_defense_android_access_copy_matches_entitlement_rules(self):
        german = values("niknolig-defense", "strings.xml")["defense_access_notice"]
        for phrase in ("4,99 €", "Kein Abo", "fünf", "NIKNOLIG bleibt kostenlos", "Notrufnummer"):
            self.assertIn(phrase, german)
        english = {
            element.attrib["name"]: element.text
            for element in ET.parse(
                resources("niknolig-defense") / "values-en/strings.xml"
            ).getroot()
        }["defense_access_notice"]
        for phrase in (
            "five consecutive 24-hour periods", "one-time €4.99", "No subscription",
            "NIKNOLIG remains free", "local emergency number",
        ):
            self.assertIn(phrase, english)
        layout = ET.parse(resources("niknolig-defense") / "layout/activity_main.xml")
        notice = next(
            view for view in layout.iter("TextView")
            if view.get(ANDROID + "text") == "@string/defense_access_notice"
        )
        self.assertNotEqual("true", notice.get(ANDROID + "clickable"))
        self.assertEqual(
            {
                "@+id/support_contact_button",
                "@+id/learning_profile_button",
                "@+id/assistant_button",
                "@+id/chat_button",
                "@+id/ai_subscription_button",
                "@+id/tasks_button",
                "@+id/device_status_button",
                "@+id/warnings_button",
                "@+id/website_button",
                "@+id/security_dashboard_button",
                "@+id/device_link_button",
                "@+id/defense_access_button",
                "@+id/messages_button",
                "@+id/notifications_button",
                "@+id/settings_button",
                "@+id/main_retry_button",
                "@+id/sign_out_button",
            },
            {button.get(ANDROID + "id") for button in layout.iter("Button")},
        )

    def test_download_page_does_not_invent_installable_releases(self):
        page = DownloadPageParser()
        page.feed((ROOT / "docs/download/index.html").read_text())
        links = [attrs["href"] for tag, attrs in page.elements if tag == "a"]
        self.assertEqual(
            {
                "#inhalt", "#installation", "#defense-zugang",
                "https://niknolig.com/", "https://defense.niknolig.com/",
            },
            set(links),
        )
        ids = {attrs["id"] for _, attrs in page.elements if "id" in attrs}
        for link in links:
            if link.startswith("#"):
                self.assertIn(link[1:], ids)
        text = " ".join(" ".join(page.text).split())
        self.assertEqual(2, text.count("Google Play: Veröffentlichung nicht verifiziert"))
        self.assertEqual(2, text.count("App Store: Veröffentlichung nicht verifiziert"))
        self.assertEqual(2, text.count("Kein bestätigter TestFlight-Einladungslink"))
        for phrase in (
            "fünf aufeinanderfolgende 24-Stunden-Zeiträume",
            "getrennter kostenloser Defense-Zugang für 48 Stunden",
            "nicht allein wegen eines abgelaufenen Tests oder fehlender Zahlung",
            "Prüfung ist noch nicht festgelegt",
            "Keine Zahlungsmethode", "keine automatische Zahlung",
            "nicht der Zugang zu NIKNOLIG", "keine Notfallhilfe",
        ):
            self.assertIn(phrase, text)
        self.assertIn("48 Stunden", text)
        self.assertFalse(any(tag in ("form", "script") for tag, _ in page.elements))


if __name__ == "__main__":
    unittest.main()
