"""The words the feeds and the subscribe page add, in Polish and English (AC6.2).

What Librus sends is never translated: subjects, teachers, topics, contents and the names of free
days. A homework category is one of those too, except that in English an exam or a quiz is called by
that word.
"""

from dataclasses import dataclass

PL, EN = "pl", "en"
LANGUAGES = (PL, EN)


@dataclass(frozen=True)
class Labels:
    timetable_calendar: str
    events_calendar: str
    homework_calendar: str
    cancelled: str
    substitution: str
    meeting: str
    free_day: str
    homework: str
    event: str  # an entry whose category has no name
    exam: str | None  # None: the category's own name
    quiz: str | None
    teacher: str
    entry_type: str
    lesson_number: str
    meeting_topic: str  # a meeting that has none
    free_day_name: str  # a free day that has none
    notice_title: str
    notice_text: str


_LABELS = {
    PL: Labels(
        timetable_calendar="Synergia",
        events_calendar="Synergia Wydarzenia",
        homework_calendar="Synergia Zadania",
        cancelled="Odwołane",
        substitution="Zastępstwo",
        meeting="Zebranie",
        free_day="Wolne",
        homework="Zadanie",
        event="Wydarzenie",
        exam=None,
        quiz=None,
        teacher="Nauczyciel",
        entry_type="Typ",
        lesson_number="Lekcja nr",
        meeting_topic="Zebranie z rodzicami",
        free_day_name="Dzień wolny",
        notice_title="[Zadania] Zadania domowe są niedostępne",
        notice_text=(
            "Librus nie udostępnia listy zadań domowych dla tego konta (może to być płatny "
            "dodatek). Pozostałe kalendarze działają normalnie."
        ),
    ),
    EN: Labels(
        timetable_calendar="Synergia",
        events_calendar="Synergia Events",
        homework_calendar="Synergia Homework",
        cancelled="Cancelled",
        substitution="Substitute",
        meeting="Meeting",
        free_day="Day off",
        homework="Homework",
        event="Event",
        exam="Exam",
        quiz="Quiz",
        teacher="Teacher",
        entry_type="Type",
        lesson_number="Lesson",
        meeting_topic="Parent-teacher meeting",
        free_day_name="Day off",
        notice_title="[Homework] Homework is not available",
        notice_text=(
            "Librus does not give a homework list for this account (it may be a paid add-on). "
            "The other calendars work as usual."
        ),
    ),
}


def labels(language: str) -> Labels:
    """The labels of a language in `LANGUAGES`."""
    return _LABELS[language]


@dataclass(frozen=True)
class PageLabels:
    """The words of the subscribe page."""

    title: str
    skip_to_content: str
    language: str
    token_label: str
    token_hint: str
    token_wrong: str
    sign_in: str
    intro: str
    share_warning: str  # not in shared mode, where a link gives away more
    calendar_feed: str
    events_feed: str
    homework_feed: str
    subscribe: str
    url_label: str  # {} is HTTP or HTTPS
    copy: str
    copied: str
    copy_failed: str
    qr: str
    qr_name: str
    qr_hint: str
    google_hint: str
    no_children: str
    unavailable: str
    retry: str
    shared_mode: str
    http_note: str
    builder_open: str
    builder_title: str
    builder_intro: str
    builder_child: str
    builder_feed: str
    builder_show: str
    builder_none_is_all: str
    builder_types: str
    type_names: dict[str, str]
    builder_subjects: str
    builder_no_subjects: str
    builder_cancelled: str
    cancelled_names: dict[str, str]
    builder_reminder: str
    builder_remind_day: str
    builder_remind_time: str
    remind_names: tuple[str, ...]  # off, then 0 to 7 days before
    builder_lang: str
    builder_make: str
    builder_result: str
    builder_time_error: str
    builder_subjects_error: str  # {} is how many subjects a link may name
    builder_invalid: str
    advanced_note: str


_PAGE_LABELS = {
    PL: PageLabels(
        title="Kalendarze szkolne",
        skip_to_content="Przejdź do treści",
        language="Język",
        token_label="Token dostępu",
        token_hint=(
            "Wartość ACCESS_TOKEN z konfiguracji serwera. To nie jest hasło do Librusa."
        ),
        token_wrong="Nieprawidłowy token. Sprawdź ACCESS_TOKEN i spróbuj ponownie.",
        sign_in="Otwórz stronę",
        intro="Wybierz kalendarz i dodaj go na telefonie lub komputerze.",
        share_warning=(
            "Każdy, kto ma link, widzi ten kalendarz, więc udostępniaj go tylko "
            "zaufanym osobom."
        ),
        calendar_feed="Plan lekcji",
        events_feed="Sprawdziany i wydarzenia",
        homework_feed="Zadania domowe",
        subscribe="Subskrybuj",
        url_label="Link {}",
        copy="Kopiuj link",
        copied="Link skopiowany.",
        copy_failed="Nie udało się skopiować. Link jest zaznaczony, skopiuj go ręcznie.",
        qr="Pokaż kod QR",
        qr_name="Kod QR do subskrypcji",
        qr_hint="Zeskanuj aparatem telefonu, aby dodać ten kalendarz.",
        google_hint=(
            "Kalendarz Google: na komputerze wybierz „Inne kalendarze”, potem "
            "„Z adresu URL”, i wklej skopiowany link."
        ),
        no_children="Na tym koncie nie ma dzieci.",
        unavailable="Librus jest teraz niedostępny. Spróbuj ponownie za kilka minut.",
        retry="Spróbuj ponownie",
        shared_mode=(
            "Uwaga: każdy link i kod QR zawiera ACCESS_TOKEN, czyli token "
            "administratora. Kto go dostanie, otworzy wszystkie kalendarze i tę stronę. "
            "Zalecamy FEED_TOKENS_MODE=per-feed. Dotychczasowe subskrypcje trzeba będzie "
            "wtedy dodać od nowa."
        ),
        http_note=(
            "Te linki używają HTTP, bez szyfrowania. Niektóre aplikacje kalendarza "
            "wymagają HTTPS. Jeśli serwer ma adres HTTPS, ustaw go w PUBLIC_URL."
        ),
        builder_open="Ustaw własny link",
        builder_title="Własny link",
        builder_intro="Wybierz, co ma być w kalendarzu. Dostaniesz gotowy link i kod QR.",
        builder_child="Dziecko",
        builder_feed="Kalendarz",
        builder_show="Pokaż opcje",
        builder_none_is_all="Jeśli nic nie zaznaczysz, zostaną wszystkie.",
        builder_types="Rodzaje wpisów",
        type_names={
            "exam": "Sprawdziany",
            "quiz": "Kartkówki",
            "other": "Inne wpisy",
            "meeting": "Zebrania",
            "freeday": "Dni wolne",
        },
        builder_subjects="Przedmioty",
        builder_no_subjects=(
            "Lista przedmiotów jest teraz niedostępna. Spróbuj ponownie później."
        ),
        builder_cancelled="Odwołane lekcje",
        cancelled_names={"hide": "Ukryj", "show": "Pokaż", "strike": "Przekreśl"},
        builder_reminder="Przypomnienie",
        builder_remind_day="Kiedy",
        builder_remind_time="Godzina",
        remind_names=(
            "Wyłączone",
            "W dniu wydarzenia",
            "1 dzień wcześniej",
            "2 dni wcześniej",
            "3 dni wcześniej",
            "4 dni wcześniej",
            "5 dni wcześniej",
            "6 dni wcześniej",
            "7 dni wcześniej",
        ),
        builder_lang="Język słów dodawanych w kalendarzu",
        builder_make="Utwórz link",
        builder_result="Twój link",
        builder_time_error="Podaj godzinę przypomnienia w formacie GG:MM.",
        builder_subjects_error=(
            "Zaznacz najwyżej {} przedmiotów (przy bardzo długich nazwach mniej)."
        ),
        builder_invalid="Nie można utworzyć linku z tych opcji. Wybierz je ponownie.",
        advanced_note=(
            "Dla zaawansowanych: filtry można też dopisać do linku ręcznie, opisuje je "
            "plik README."
        ),
    ),
    EN: PageLabels(
        title="School calendars",
        skip_to_content="Skip to content",
        language="Language",
        token_label="Access token",
        token_hint=(
            "The ACCESS_TOKEN value from the server configuration. It is not your Librus "
            "password."
        ),
        token_wrong="Wrong token. Check ACCESS_TOKEN and try again.",
        sign_in="Open the page",
        intro="Pick a calendar and add it on your phone or computer.",
        share_warning=(
            "Anyone who has a link can see that calendar, so share it only with people "
            "you trust."
        ),
        calendar_feed="Lessons",
        events_feed="Exams and events",
        homework_feed="Homework",
        subscribe="Subscribe",
        url_label="{} link",
        copy="Copy link",
        copied="Link copied.",
        copy_failed="Could not copy. The link is selected, so copy it by hand.",
        qr="Show QR code",
        qr_name="QR code to subscribe",
        qr_hint="Scan it with your phone camera to add this calendar.",
        google_hint=(
            "Google Calendar: on a computer, choose “Other calendars”, then “From URL”, "
            "and paste the copied link."
        ),
        no_children="This account has no children.",
        unavailable="Librus is not available right now. Try again in a few minutes.",
        retry="Try again",
        shared_mode=(
            "Warning: every link and QR code holds ACCESS_TOKEN, the admin token. "
            "Anyone who gets it can open every calendar and this page. "
            "We recommend FEED_TOKENS_MODE=per-feed. You will then have to add your "
            "current subscriptions again."
        ),
        http_note=(
            "These links use HTTP, without encryption. Some calendar apps need HTTPS. "
            "If the server has an HTTPS address, set it as PUBLIC_URL."
        ),
        builder_open="Make a custom link",
        builder_title="Custom link",
        builder_intro="Choose what the calendar holds and get a ready link and QR code.",
        builder_child="Child",
        builder_feed="Calendar",
        builder_show="Show options",
        builder_none_is_all="If you tick none, all of them stay.",
        builder_types="Entry types",
        type_names={
            "exam": "Exams",
            "quiz": "Quizzes",
            "other": "Other entries",
            "meeting": "Meetings",
            "freeday": "Days off",
        },
        builder_subjects="Subjects",
        builder_no_subjects="The subject list is not available right now. Try again later.",
        builder_cancelled="Cancelled lessons",
        cancelled_names={"hide": "Hide", "show": "Show", "strike": "Cross out"},
        builder_reminder="Reminder",
        builder_remind_day="When",
        builder_remind_time="Time",
        remind_names=(
            "Off",
            "On the day",
            "1 day before",
            "2 days before",
            "3 days before",
            "4 days before",
            "5 days before",
            "6 days before",
            "7 days before",
        ),
        builder_lang="Language of the words the calendar adds",
        builder_make="Make link",
        builder_result="Your link",
        builder_time_error="Enter the reminder time as HH:MM.",
        builder_subjects_error=(
            "Tick at most {} subjects (fewer if the names are very long)."
        ),
        builder_invalid="These options cannot make a link. Choose them again.",
        advanced_note=(
            "Advanced: you can also type filters at the end of a link. The README lists "
            "them."
        ),
    ),
}


def page_labels(language: str) -> PageLabels:
    """The subscribe page's words in a language in `LANGUAGES`."""
    return _PAGE_LABELS[language]
