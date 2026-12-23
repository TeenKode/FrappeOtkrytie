# Зачисление, посещаемость и штатные фильтры списков

В локальный пакет добавлены **74 ключа**: 42 сообщения и подписи Education,
31 контекстный ключ Frappe и одна общая подпись «Используется». В сообщениях
о посещаемости и зачислении сохранены подстановки ссылок, дат и номеров строк.
В отчёте контакты первого и второго законного представителя различаются.
Изменены только русский каталог приложения и его версия, не стандартные
приложения, поля, данные, права или сохранённые фильтры. Старые записи переводов PO
сохранены побайтно, включая переводы для HR и бухгалтерии.

### Почему поменялся исходный счётчик

В ERPNext 106 стандартных фильтров лежат внутри каталогов DocType. Старый
сканер принимал их `name` (например, `Asset-In Use`) за название формы.
В закреплённом Frappe `desk/doctype/list_filter/list_filter.py:autoname`
формирует служебный ID. Текст в списке выводится через `get_layout_label`
в `public/js/frappe/list/list_filter/list_filter_api.js`: для стандартного
фильтра переводится **filter_name**, для личного название остаётся как введено.
Данные и маршруты при этом по-прежнему используют исходные значения.
Другая поверхность, подсказка в редакторе списка, может показывать исходное
имя: это не утверждение о полном переводе интерфейса.

| Измерение (те же 21 736 мест видимых метаданных) | Без перевода |
|---|---:|
| Старый сканер, каталог dev6 | 1 092 |
| Исправленный сканер, тот же каталог dev6 | 987 |
| Исправленный сканер с dev7 | 955 |

Из 106 реальных подписей фильтров 80 уже переведены в ERPNext, 25 наследуются.
В dev7 переведена оставшаяся подпись `In Use`. Она же используется как заголовок
ошибки Frappe Flow для занятого имени. Ещё 31 новое место видимых метаданных —
подписи и подсказки Frappe. Отдельно, **в коде Education** пропусков стало
44 вместо 91: 42 новых ключа покрывают 47 вызовов. Сообщение о запрете
самостоятельной записи относится к программе: обе ветки проверяют
`Program.allow_self_enroll`, хотя в английском исходнике написано «course».
Неоднозначная общая строка `Applied` и три подписи `Nationality` не изменены.
В отдельном [инвентаре форм Education](../education-locale.tsv) осталось 8 пропусков;
он также содержит три подписи школьного дома из dev6 и шесть новых сообщений.
Полные счётчики — [до](native-locale-filters-before-dev7.json) и
[после](native-locale-education-desk-filters.json); [80 мест применения](education-desk-filters-locale.tsv).

### Воспроизведение на закреплённых исходниках

Из корня проекта, где `APPS` — каталог четырёх чистых checkout из
`deploy/stack.lock.json`, а текущий Python имеет Babel 2.18.0:

```sh
python scripts/native_locale_audit.py "$APPS" --classify-technical \
  --rows /tmp/otkrytie-dev7-rows.tsv --check-summary docs/localization/native-locale-education-desk-filters.json
python scripts/frappe_admin_locale_inventory.py /tmp/otkrytie-dev7-rows.tsv --profile education-desk-filters --check
python -c 'import csv,json; rows=csv.DictReader(open("/tmp/otkrytie-dev7-rows.tsv",encoding="utf8",newline=""),delimiter="\t"); print(json.dumps([{k:r[k] for k in ("path","text","russian")} for r in rows if r["app"]=="erpnext" and "/list_filter/" in r["path"] and r["reference"]=="filter_name" and r["disposition"]=="visible_metadata"]))' | node scripts/check_list_filter_locale.mjs "$APPS"
```

Последний шаг выполняет оригинальный JS Frappe на 106 JSON-пресетах ERPNext,
проверяет русские названия, английский без словаря, сохранение названия личного
фильтра и отсутствие перевода у составного ID. Это проверка функций. Открытие форм в браузере и обновление рабочего сайта
она не проверяет.
