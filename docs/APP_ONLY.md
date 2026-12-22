# Установить только приложение «Открытие»

Если Frappe, ERPNext, Education и HRMS 16 уже есть в одном локальном Docker-образе, не нужно их пересобирать. Поставка приложения состоит из собственного GPL wheel и исходного архива; зависимые приложения в них не входят. Для Docker сделайте маленький **локальный** слой из существующего точного образа четверки. Такой слой наследует базовые слои, но их никому не отправляет. Не выполняйте `docker push`; полная поставка из GHCR остаётся отдельной задачей.

Ниже пример для одного сайта, стандартного `frappe_docker`, Linux/amd64 и Python 3.14 внутри существующего контейнера. Требуется штатная layered-схема с каталогом ресурсов в образе (`sites/assets` после запуска ссылается на `/home/frappe/frappe-bench/assets`); скрипт проверяет её на временном контейнере. Если текущий состав отличается, репетируйте на копии перед переходом. На рабочем сервере не выполняйте `bench update`, `new-site`, `reinstall`, `down -v` и не устанавливайте приложение через pip в запущенный контейнер.

Если приложение **уже установлено**, для следующих версий используйте [одну команду `otkrytie-update`](APP_UPDATE.md).

## 1. Получить wheel приложения

Используйте артефакты `otkrytie-…-py3-none-any.whl`, `otkrytie-….tar.gz` и `SHA256SUMS` с одного проверенного релиза приложения. Не используйте догаданный тег. Пока подходящего релиза нет, для репетиции можно собрать **только приложение** из проверенного точного коммита этого репозитория:

```bash
python3 -m venv .venv-package
. .venv-package/bin/activate
python -m pip install flit_core==3.12.0
python scripts/build_app_package.py ./app-dist
(cd app-dist && sha256sum -c SHA256SUMS)
```

Скрипт выдаёт wheel, исходник и хэши; он не обращается к Frappe, Docker или реестру. Для локального слоя используйте `scripts/build_app_overlay.sh` из той же ревизии, что и артефакты.

## 2. Собрать локальный слой до окна обслуживания

Используйте **тот же** Compose-проект, рабочий каталог, исходные `-f` и `--env-file`. `dc` ниже означает вашу исходную команду. Один раз сохраните вывод, какой точный образ использует каждый работающий процесс Frappe. Все эти процессы должны быть на одном исходном образе.

```bash
dc exec -T backend bench version --format json
dc exec -T backend env/bin/python --version
OLD_ID=$(docker inspect -f '{{.Image}}' "$(dc ps -q backend)")
# Перед первым слоем сохраните точный исходный четырёхкомпонентный образ под своим локальным тегом.
ORIGINAL="otkrytie-four-apps-original:sha-${OLD_ID#sha256:}"
retained=$(docker image inspect -f '{{.Id}}' "$ORIGINAL" 2>/dev/null || true)
if [[ -n $retained && $retained != "$OLD_ID" ]]; then
  echo 'Этот локальный тег уже указывает на другой образ. Остановитесь.' >&2
  exit 1
fi
docker image tag "$OLD_ID" "$ORIGINAL"
# Файлы из одного проверенного источника. Укажите имя своего wheel.
WHEEL='./app-dist/otkrytie-0.1.0.dev2-py3-none-any.whl' # пример имени; берите реально проверенный файл
WHEEL_SHA=$(awk -v f="$(basename "$WHEEL")" '$2==f {print $1}' ./app-dist/SHA256SUMS)
CANDIDATE="otkrytie-local:app-${OLD_ID:7:12}-${WHEEL_SHA:0:12}"
bash scripts/build_app_overlay.sh "$OLD_ID" "$WHEEL" "$WHEEL_SHA" "$CANDIDATE"
```

Хост должен видеть именно свой локальный образ. Скрипт принимает локальный Unix-сокет Docker, проверяет драйвер `docker` текущего контекста и не переключает его. Временный тег базового образа создаётся в пространстве `localhost`, а не в Docker Hub; при отсутствии точного локального образа сборка останавливается. В новый слой офлайн ставится один wheel без зависимостей. Штатная `bench compile-po-to-mo --app otkrytie --locale ru --force` компилирует только его русский каталог **в новый образ**. Скрипт прекращает работу, если отсутствует собранный каталог или поменялись исходные слои, версии, ветки или известные коммиты приложений. Новый тег не заменяет исходный. Для следующих версий сохраняйте отдельно **исходный** четырёхкомпонентный образ и **текущий** слой приложения. Новый слой стройте снова поверх сохранённого исходного образа без `otkrytie`, не поверх текущего слоя приложения. Для отката сохраните текущий слой с согласованной копией его данных. Заменять исходную четвёрку можно только после отдельной проверки обновления.

До применения проверяйте состав на копии своего сайта. Если Python в исходном образе не 3.14, не меняйте его ради этой процедуры.

### Если `otkrytie` уже установлен (например, `dev1` → `dev2`)

Не используйте первый блок для сохранения исходного образа повторно: работающий контейнер теперь уже содержит приложение. Возьмите образ работающего слоя для отката, а **основу нового слоя** найдите по метке, которую добавил скрипт сборки проекта. Оба образа должны существовать локально:

```bash
ACTIVE_ID=$(docker inspect -f '{{.Image}}' "$(dc ps -q backend)")
ORIGINAL_ID=$(docker image inspect -f '{{ index .Config.Labels "io.teenkode.otkrytie.base-image-id" }}' "$ACTIVE_ID")
[[ $ORIGINAL_ID =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Не определён исходный образ, остановитесь.' >&2; exit 1; }
ORIGINAL="otkrytie-four-apps-original:sha-${ORIGINAL_ID#sha256:}"
test "$(docker image inspect -f '{{.Id}}' "$ORIGINAL")" = "$ORIGINAL_ID" || exit 1
# WHEEL и WHEEL_SHA берите из новой проверенной поставки, как показано выше.
CANDIDATE="otkrytie-local:app-${ORIGINAL_ID:7:12}-${WHEEL_SHA:0:12}"
bash scripts/build_app_overlay.sh "$ORIGINAL_ID" "$WHEEL" "$WHEEL_SHA" "$CANDIDATE"
```

Если исходный тег или образ утрачен, не подставляйте похожий образ и не собирайте новый слой поверх текущего `otkrytie`. Восстановите **точный** исходный образ из вашего архива и проверьте его ID. Сохраните текущие Compose-файлы и образ `ACTIVE_ID` для отката. В разделе 3 используйте тот же проект, сайт и тома, но **пропустите `install-app`**: приложение уже зарегистрировано в БД. Выполните `migrate`, убедитесь, что `verify_site` показывает ожидаемую версию приложения, проверьте RU/EN и файлы. Не переустанавливайте Frappe или БД.

## 3. Подключить приложение к правильному сайту

Прежде чем менять действующий проект, [выполните пункт 1 раздела B](INSTALLATION.md#b-добавление-в-уже-работающий-сайт) для инвентаризации и сохранения исходных образов и отдельно пункт 3 для полного бэкапа БД, public/private файлов, конфигурации/ключей и пробного восстановления. Пункт 2 про получение полного образа не нужен для этого локального слоя. Сохраните старый Compose и исходное состояние служб. Никаких миграций без проверенного восстановления.

Для сгенерированного Compose сохраните отдельный override вроде `app-only.override.yml`. Подставьте **реальный** `CANDIDATE`, который уже есть на этом хосте:

```yaml
x-otkrytie-image: &otkrytie-image
  image: otkrytie-local:проверенный-локальный-тег
  pull_policy: never
services:
  configurator: *otkrytie-image
  backend: *otkrytie-image
  frontend: *otkrytie-image
  websocket: *otkrytie-image
  queue-short: *otkrytie-image
  queue-long: *otkrytie-image
  scheduler: *otkrytie-image
```

`dc_new` означает прежнюю команду **с этим дополнительным** последним `-f app-only.override.yml`. Сохраните те же project name, MariaDB, Redis, точки монтирования, прокси и сертификаты. Укажите реальный каталог сайта в `SITE`. Выполняйте в окно обслуживания с уже заблокированной записью и остановленными очередями:

```bash
dc_new config --images
dc stop backend frontend websocket queue-short queue-long scheduler
dc_new run --rm --no-deps configurator
dc_new up -d --no-deps --force-recreate backend
dc_new exec -T backend grep -Fx otkrytie sites/apps.txt
dc_new exec -T backend readlink sites/assets
dc_new exec -T backend test -s sites/assets/locale/ru/LC_MESSAGES/otkrytie.mo
# Первый раз, только если otkrytie ещё не установлен на этом сайте:
dc_new exec -T backend bench --site "$SITE" install-app otkrytie
dc_new exec -T backend bench --site "$SITE" migrate
dc_new exec -T backend bench --site "$SITE" execute otkrytie.checks.verify_site
```

Конфигуратор регистрирует приложение в общих `sites/apps.txt`; это ещё не установка на конкретный сайт. [Штатная команда перевода](https://docs.frappe.io/framework/user/en/bench-compile-po-to-mo) уже отработала при сборке локального слоя. При запуске официальный entrypoint связывает `sites/assets` с запечённым каталогом каждого контейнера. Не компилируйте перевод вручную в рабочем контейнере: такая правка исчезнет после его пересоздания. У этой версии нет своих CSS/JS-бандлов; пересобирать ресурсы остальных приложений не нужно.

Запустите через `dc_new up -d --no-deps` только те службы, которые ранее были запущены. Убедитесь, что каждая служба использует новый локальный образ; затем `dc_new exec -T backend bench --site "$SITE" set-maintenance-mode off` и проверьте вход, штатные формы и вложения, пока внешний доступ ещё ограничен. Если всё прошло, верните прежний доступ (см. только пункт **B.5** [основной инструкции](INSTALLATION.md#b-добавление-в-уже-работающий-сайт)). При неудачной миграции не запускайте прежний код на уже изменённой БД: верните прежние Compose и образ и восстановите согласованный комплект БД и файлов на изолированной копии перед переключением.

**Обычный Bench без Docker:** после проверенного бэкапа используйте официальный `bench get-app --skip-assets` из проверенного репозитория (или `file:///…/otkrytie` для точного локального Git-чекаута), затем ту же команду `compile-po-to-mo`, `bench --site "$SITE" install-app otkrytie` и `migrate`. Не обновляйте четыре остальных приложения ради этой установки.
