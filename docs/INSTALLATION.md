# Установка приложения «Открытие»

**Состояние:** это инструкция для тестового кандидата и будущего проверенного образа, а не объявление релиза. Сборка PR остаётся на runner и не публикуется в GHCR. Не подставляйте выдуманный тег, `latest` или адрес upstream `frappe/erpnext`: в последнем нет всего школьного набора.

## Что устанавливается

Один образ для всех процессов Frappe: Framework, ERPNext, Education, HRMS и дополнительное приложение `otkrytie`. В каталоге Bench код приложения может присутствовать без установки **на конкретный сайт**. Проверять нужно оба уровня: `bench version` и `bench --site "$SITE" list-apps`. Приложение не создаёт дубли карточек и не меняет технические имена полей; русские подписи видны в штатных формах Student и Guardian при русском языке пользователя. Английские подписи остаются прежними.

Использованы [официальный frappe_docker](https://github.com/frappe/frappe_docker/tree/632dc485163f444c053b75e0195b99503ad84b8b), его layered Containerfile, конфигуратор, Compose и Bench. Официальный одноапповый пример CI не проверяет весь школьный набор: наш тонкий слой добавляет точную копию расширения, контроль ревизий и проверку сайта. [Манифест](../deploy/stack.lock.json) фиксирует четыре приложения и образы по digest. Точная ревизия собственного приложения включается в OCI label. Это не обещание побайтово одинаковых образов: зависимости пакетов upstream всё ещё разрешаются его сборщиком.

## A. Новый изолированный стенд: без учётных данных школы

Нужны Linux amd64, Git, Python 3.12+, Docker с Buildx, Compose v2, Chrome или Chromium, свободное место для образов. Выполняйте в отдельной директории из проверенного коммита **на тестовом компьютере**:

```bash
git clone https://github.com/TeenKode/FrappeOtkrytie.git
cd FrappeOtkrytie
git checkout --detach <проверенный-коммит-с-приложением>
git clone https://github.com/frappe/frappe_docker.git ../frappe_docker
git -C ../frappe_docker checkout --detach "$(python3 -c 'import json;print(json.load(open("deploy/stack.lock.json"))["frappe_docker"])')"
bash scripts/build_image.sh ../frappe_docker otkrytie:smoke
python3 -m venv .venv
. .venv/bin/activate
python -m pip install playwright==1.56.0
# Только если Google Chrome не установлен:
python -m playwright install chromium
bash scripts/smoke.sh ../frappe_docker otkrytie:smoke
```

Последняя команда создаёт случайное имя проекта Compose, **новые** тома, синтетический сайт и пароли, затем удаляет **только этот проект и его тома**. Не предназначена для установки на постоянный сайт. Проверяется создание сайта, установка пяти приложений, миграция, вход в Desk и подписи полей на стандартных формах Student и Guardian в Chromium на RU/EN. Это не проверка всех экранов, обновления с произвольной версии или восстановления реальных данных.

Для постоянного тестового стенда используйте стандартный [порядок создания сайта frappe_docker](https://github.com/frappe/frappe_docker/tree/632dc485163f444c053b75e0195b99503ad84b8b/docs) в **новом** Compose-проекте и новых томах, со своими секретами, TLS и поддерживаемым образом. После инициализации конфигуратора `docker compose run --rm backend bench new-site "$SITE"` запросит пароли интерактивно (для отдельного контейнера MariaDB в изолированном Compose обычно также указывают `--mariadb-user-host-login-scope='%'`). Затем `docker compose exec backend bench --site "$SITE" install-app erpnext education hrms otkrytie` и `docker compose exec backend bench --site "$SITE" migrate`. Запускать с **тем же** списком Compose-файлов/параметров, что и `up`. Не используйте демонстрационные пароли из примеров.

## B. Добавление в уже работающий сайт

**Не переустанавливайте Frappe, не делайте `new-site`, `reinstall` или `down -v`.** Пример ниже рассчитан на один сайт в официальном стеке. Если сайтов несколько, образ меняется для всех: отдельно инвентаризуйте, остановите запись, сохраните и проверьте все сайты. Не применяйте односайтовую процедуру к общему bench.

1. Войдите в каталог **действующего** проекта. Во всех примерах ниже `dc` — в точности его прежняя команда: сохраните имя проекта, `--env-file`, все файлы `-f` в прежнем порядке и рабочую директорию. Не запускайте второй стек с другим именем. Если используется сгенерированный единый Compose-файл, продолжайте использовать его. Сначала только чтение:

   ```bash
   # Минимальный пример: при нескольких -f, нестандартном имени или env укажите их здесь.
   dc() { docker compose "$@"; }
   SITE='имя-существующего-сайта'
   dc ps
   dc config --services
   dc config --images
   dc exec -T backend ls -1 sites
   dc exec -T backend bench version
   dc exec -T backend bench --site "$SITE" list-apps
   ```

   Подтвердите, что это нужные контейнеры/тома и настоящий **каталог сайта** (`sites/$SITE/site_config.json`), а не просто адрес прокси. Запишите исходные версии, старый image ID/digest **всех** Frappe-процессов и какие службы (включая очереди и планировщик) действительно были запущены. Старый локально собранный образ может не иметь RepoDigest: узнайте `OLD_ID=$(docker inspect -f '{{.Image}}' "$(dc ps -q backend)")`, сохраните его отдельно (`docker image save -o "$DEST/previous-image.tar" "$OLD_ID"` после создания защищённого DEST) и проверьте `docker image load` и точный image ID на изолированном хосте; для других отличающихся образов повторите. Сохраните старые ссылки/теги, чтобы при восстановлении связать их с этим image ID; сохраните исходные Compose-файлы, защищённый `.env` и параметры прокси. Не публикуйте полный вывод `dc config`: в нём могут быть секреты.

2. Используйте только утверждённый образ после зелёной проверки **той же ревизии** и репетиции на изолированной копии. Ниже `IMAGE` — полный опубликованный адрес **с настоящим digest**, не только тег. Если такой поставки ещё нет, остановитесь на стенде A. Проверьте образ без томов и сети школы:

   ```bash
   IMAGE='ghcr.io/владелец/образ@sha256:64-цифры-из-проверенного-релиза'
   docker pull "$IMAGE"
   docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$IMAGE"
   docker run --rm --network none --entrypoint bash "$IMAGE" -c 'bench version'
   ```

   Сверьте ревизию и **каждое** уже установленное приложение. Никаких пропавших кастомных приложений, понижений версий или непроверенного скачка: если состав или версия не совпадают с репетицией, остановитесь. Отдельно репетируйте обновление; добавление расширения не должно незаметно обновить/понизить ядро.

3. Назначьте окно обслуживания. Ограничьте доступ на входном прокси, дождитесь завершения фоновых задач, при наличии внешних интеграций остановите запись. Включите обслуживание и сделайте копию БД, файлов и конфигурации, пока работает старый образ. В примере `DEST` — **приватное независимое хранилище** с правами только администратора, не Git и не общая папка школы. Проверьте свободное место и доступность хранилища до остановки.

   ```bash
   umask 077
   DEST='/путь/на/независимом/хранилище/новая-папка'
   mkdir -m 700 "$DEST"
   d="sites/$SITE/private/backups/pre-otkrytie-$(date -u +%Y%m%dT%H%M%SZ)"
   dc exec -T backend bench --site "$SITE" set-maintenance-mode on
   dc stop queue-short queue-long scheduler
   dc exec -T backend mkdir -p "$d"
   dc exec -T backend bench --site "$SITE" backup --with-files --ignore-backup-conf --backup-path "/home/frappe/frappe-bench/$d"
   dc cp "backend:/home/frappe/frappe-bench/$d/." "$DEST/"
   dc cp "backend:/home/frappe/frappe-bench/sites/$SITE/site_config.json" "$DEST/site_config.json"
   dc cp "backend:/home/frappe/frappe-bench/sites/common_site_config.json" "$DEST/common_site_config.json"
   ```

   Это секретная копия, включая ключ шифрования. Сохраните её зашифрованной по принятой у вас процедуре. **До изменения работающего сайта** подтвердите состав непустых архивов и выполните проверочное восстановление БД и обоих архивов файлов на отдельной изолированной копии под прежним образом; проверьте вход, доступ к тестовым вложениям и расшифровку. Предотвратите исходящие уведомления/интеграции на копии. Отсутствие рабочего восстановления — стоп, одного архива мало. При отмене до миграции верните прежний доступ, очереди и исходное состояние обслуживания.

4. Укажите один и тот же `IMAGE` для `configurator, backend, frontend, websocket, queue-short, queue-long, scheduler` и остальных процессов **этого** bench. Не меняйте MariaDB, Redis, сертификаты, project name, маршруты и точки монтирования. В стандартном шаблоне можно задать `CUSTOM_IMAGE=ghcr.io/владелец/образ`, `CUSTOM_TAG=тег@sha256:дайджест`; настройка **должна сохраняться для следующего запуска**. В сгенерированном Compose, где значения уже раскрыты, используйте сохранённый override `image: ghcr.io/…@sha256:…` для каждого такого сервиса. Убедитесь по `dc config --images`, что изменения применились. Следующий код выполняется в окно обслуживания, пока внешняя запись заблокирована:

   ```bash
   apps=(configurator backend frontend websocket queue-short queue-long scheduler)
   dc pull "${apps[@]}"
   dc stop backend frontend websocket queue-short queue-long scheduler
   dc run --rm --no-deps configurator
   dc up -d --no-deps --force-recreate backend
   dc exec -T backend bench version
   dc exec -T backend bench --site "$SITE" list-apps
   # Только первый раз, если otkrytie ещё нет в списке сайта:
   dc exec -T backend bench --site "$SITE" install-app otkrytie
   dc exec -T backend bench --site "$SITE" migrate
   dc exec -T backend bench --site "$SITE" execute otkrytie.checks.verify_site
   ```

   При ошибке **не открывайте доступ** и не запускайте старый код на уже изменённой базе. Оцените журнал. Если исправление не было отрепетировано, верните прежние Compose и образ и восстановите согласованный комплект **БД + public files + private files + конфигурация/ключ** из шага 3; выполните проверку на восстановленной копии перед переключением. Для отдельного подготовленного сайта стандартная команда: `bench --site "$RESTORE_SITE" restore "$SQL" --with-public-files "$PUBLIC" --with-private-files "$PRIVATE"` (пути доступны внутри контейнера). У восстановленного сайта конфигурация подключения должна указывать именно на его копию БД, а ключ шифрования должен соответствовать исходному сайту. Никогда не направляйте пробное восстановление в рабочую БД.

5. После успешной проверки:

   ```bash
   # Пример: все перечисленные процессы раньше работали. Уберите те, что были остановлены.
   dc up -d --no-deps frontend websocket queue-short queue-long scheduler
   dc exec -T backend bench --site "$SITE" set-maintenance-mode off
   dc exec -T backend bench --site "$SITE" list-apps
   dc ps
   ```

   Проверьте HTTPS и вход через прежний адрес, обычную учётную запись на тестовом сайте, штатные формы ученика и представителя на RU/EN, файлы и состояние очередей. Проверьте, что было восстановлено прежнее состояние планировщика. Только после этого открывайте входной прокси. При последующих версиях схема та же, без повторного `install-app`. Не используйте `bench update` или `bench get-app` в отдельном работающем контейнере: соседние службы не получат код, а при пересоздании он исчезнет.

Действующий TLS-терминатор и сертификат при добавлении приложения менять не нужно. Публикация GHCR, настройка нового постоянного HTTPS, учения по восстановлению и обновление конкретного Proxmox-сайта — отдельные проверки этапа 1, а не результат CI этого PR.
