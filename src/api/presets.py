"""Suggested questions. Live mode also accepts free text about the selected thread."""

from investigator.mail import Thread


def presets(thread: Thread) -> list[str]:
    name = thread.messages[0].sender.split()[0]
    return [
        f"What do I owe {name}, and when?",
        f"What is {name} still waiting on?",
        "Is there a deadline, and did it change?",
    ]
