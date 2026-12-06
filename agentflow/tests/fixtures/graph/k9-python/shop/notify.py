from typing import Protocol


class Notifier(Protocol):
    def send(self, text: str) -> None: ...


class EmailNotifier(Notifier):
    def send(self, text: str) -> None:
        print("mail", text)


class SmsNotifier(Notifier):
    def send(self, text: str) -> None:
        print("sms", text)
