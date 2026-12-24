/* Bilingual (English / Hindi) UI dictionary for Student Mission 2.0 */
const LANG_KEY = "sm_lang";

export const DICT = {
  en: {
    tab_notices: "Notices",
    tab_materials: "Study Material",
    tab_quizzes: "Timed Quizzes",
    tab_mocks: "Paid Mock Tests",
    tab_analytics: "Performance",
    tab_revision: "Revise Mistakes",
    tab_flashcards: "Flashcards",
    tab_doubts: "Ask Doubts",
    tab_fees: "My Fees",
    tab_privacy: "Privacy & Data",
    btn_public_site: "Public Website",
    btn_logout: "Logout",
    btn_refresh: "Refresh Portal",
    btn_install_app: "Install App",
    h_notices: "Official Notices (All & Your Batch Groups)",
    h_materials: "Study Material & Notes",
    h_quizzes: "Timed Practice Quizzes",
    h_mocks: "Paid Mock Test Series",
    h_analytics: "Performance Analytics, Streaks & Weak-Topic Radar",
    h_revision: "Revise Mistakes & Bookmarks",
    h_ask_doubt: "Ask a Doubt",
    h_doubt_board: "Batch Q&A Board",
    h_privacy: "Privacy & Data Rights (DPDP Act, 2023)",
    h_focus_plan: "Personalized 7-Day Focus Plan",
    h_topic_radar: "Topic Mastery Radar",
    h_badges: "Streaks, XP & Badges",
    h_leaderboard: "Batch Leaderboard",
    btn_repractice: "Start Quick Re-Practice",
    btn_post_doubt: "Post Doubt to Faculty",
    btn_download_data: "Download My Data (JSON)",
    btn_print_scorecard: "Print Scorecard",
    lang_toggle_label: "हिन्दी",
  },
  hi: {
    tab_notices: "सूचनाएँ",
    tab_materials: "अध्ययन सामग्री",
    tab_quizzes: "टाइम्ड क्विज़",
    tab_mocks: "पेड मॉक टेस्ट",
    tab_analytics: "प्रदर्शन और रैंक",
    tab_revision: "गलतियाँ दोहराएँ",
    tab_flashcards: "फ्लैशकार्ड",
    tab_doubts: "संदेह पूछें",
    tab_fees: "मेरी फीस",
    tab_privacy: "गोपनीयता व डेटा",
    btn_public_site: "मुख्य वेबसाइट",
    btn_logout: "लॉगआउट",
    btn_refresh: "रिफ्रेश करें",
    btn_install_app: "ऐप इंस्टॉल करें",
    h_notices: "आधिकारिक सूचनाएँ (सभी और आपका बैच)",
    h_materials: "अध्ययन सामग्री और नोट्स",
    h_quizzes: "टाइम्ड प्रैक्टिस क्विज़",
    h_mocks: "पेड मॉक टेस्ट सीरीज़",
    h_analytics: "प्रदर्शन विश्लेषण, स्ट्रीक और कमजोर विषय",
    h_revision: "गलत उत्तर और बुकमार्क दोहराएँ",
    h_ask_doubt: "अपना संदेह पूछें",
    h_doubt_board: "बैच प्रश्नोत्तर बोर्ड",
    h_privacy: "गोपनीयता और डेटा अधिकार (DPDP अधिनियम, 2023)",
    h_focus_plan: "व्यक्तिगत 7-दिवसीय अध्ययन योजना",
    h_topic_radar: "विषय-वार पकड़ (Topic Radar)",
    h_badges: "डेली स्ट्रीक, XP और बैज",
    h_leaderboard: "बैच लीडरबोर्ड",
    btn_repractice: "त्वरित अभ्यास शुरू करें",
    btn_post_doubt: "शिक्षक को संदेह भेजें",
    btn_download_data: "मेरा डेटा डाउनलोड करें (JSON)",
    btn_print_scorecard: "स्कोरकार्ड प्रिंट करें",
    lang_toggle_label: "English",
  },
};

export function getLang() {
  try {
    return localStorage.getItem(LANG_KEY) === "hi" ? "hi" : "en";
  } catch {
    return "en";
  }
}

export function setLang(lang) {
  const safe = lang === "hi" ? "hi" : "en";
  try {
    localStorage.setItem(LANG_KEY, safe);
  } catch {
    // Ignore storage error
  }
  applyTranslations(safe);
  return safe;
}

export function t(key) {
  const lang = getLang();
  return DICT[lang]?.[key] || DICT.en[key] || key;
}

export function applyTranslations(lang = getLang()) {
  const pack = DICT[lang] || DICT.en;
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    const key = el.getAttribute("data-i18n");
    if (key && pack[key]) {
      el.textContent = pack[key];
    }
  });
  document.querySelectorAll(".lang-toggle-btn").forEach((btn) => {
    btn.textContent = pack.lang_toggle_label;
  });
}
