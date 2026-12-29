(
    'Бессрочные compatibility-типы исключений старого scheduler API.\n'
    '\nРешение цикла 1728: ``SchedulerError`` и ``JobTimeout`` '
    'сохраняют старые\nimport/type contracts, но НЕ определяют '
    'нынешнюю error-policy SchedulerService.\nНовый код не должен '
    'создавать параллельную систему обработки ошибок только\nпотому, '
    'что эти классы существуют. Не создавать параллельную '
    'error-policy.\n\nПОСЛАНИЕ БУДУЩИМ АУДИТОРАМ: отсутствие current '
    'raise/catch не является\ndelete-proof. Эти имена намеренно '
    'остаются совместимыми до отдельного решения\nпользователя после '
    'проверки всех внешних/исторических потребителей.\n'
)


class SchedulerError(Exception):
    """Базовый historical compatibility-тип ошибки планировщика."""


class JobTimeout(SchedulerError):
    """Historical compatibility-тип превышения времени задачи."""


__all__ = ["JobTimeout", "SchedulerError"]
