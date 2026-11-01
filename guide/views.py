from django.http import Http404
from django.shortcuts import render
from django.template.loader import select_template
from django.utils.translation import get_language

from .topics import FALLBACK_LANGUAGES, TOPICS


def topic_template(topic):
    language = (get_language() or "fi").split("-")[0]
    languages = [language] + [lang for lang in FALLBACK_LANGUAGES if lang != language]
    return select_template([f"guide/{lang}/{topic}.html" for lang in languages])


def topic(request, topic="index"):
    if topic not in TOPICS:
        raise Http404
    context = {
        "topic": topic,
        "title": TOPICS[topic],
        "body": topic_template(topic).render({"request": request}, request),
        "topics": TOPICS,
    }
    if request.headers.get("HX-Request"):
        return render(request, "guide/panel.html", context)
    return render(request, "guide/page.html", context)
