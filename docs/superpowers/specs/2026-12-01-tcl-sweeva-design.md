# TCL Sweeva – integracja Home Assistant (projekt)

Data: 2026-12-01 · Status: zatwierdzony zakres, przed planem

## Cel i dlaczego

Odkurzacz TCL Sweeva 2000 (RV2014B) działa tylko w aplikacji TCL Home – nie ma go w Tuya/Smart Life
ani w żadnej istniejącej integracji HA. Chcemy mieć go w Home Assistant, żeby **wiedzieć, kiedy było
ostatnie sprzątanie, ile trwało, na jakim programie, jakie jest zużycie akcesoriów** oraz móc nim
sterować z HA (automatyzacje, dashboard).

Właściciel nie chce ponownie parować odkurzacza, więc jedyną drogą jest chmura TCL Home.

## Cele

- Encja `vacuum`: start, pauza, powrót do bazy, sprzątanie punktowe (spot), wzdłuż krawędzi (edge),
  moc ssania, „znajdź robota”, status, bateria.
- Sensory ostatniego sprzątania: start, czas trwania, program; liczba i łączny czas sprzątań.
- Akcesoria: pozostały czas szczotki głównej, bocznej i filtra + przyciski resetu.
- Błędy/ostrzeżenia z czytelnym opisem.
- Przełącznik podświetlenia przycisku, diagnostyczny sensor `odographNum`.
- Instalacja przez HACS, konfiguracja w UI (e-mail + hasło konta TCL Home).

## Poza zakresem (na teraz)

- Harmonogramy (`/v3/task/*`) – API znane, można dodać później.
- Ręczne sterowanie strzałkami (`directionControl` przez `invokeService`).
- Mapa / pozycja robota – osobny projekt (kamera + marker albo ESP32 z czujnikiem optycznym).
- Natychmiastowe aktualizacje przez MQTT AWS IoT (push) – ewentualnie w kolejnej wersji.
- Inne urządzenia TCL (TV, klimatyzatory) – integracja ma ignorować wszystko poza `category == "RV"`.

## Anty-cele

- Integracja nie może blokować pętli zdarzeń HA (boto3 tylko w executorze).
- Nie może zalewać chmury TCL zapytaniami (konto mogłoby zostać zablokowane) – stan co 30 s, historia
  tylko gdy potrzeba.
- Nie przechowuje hasła w logach ani diagnostyce (diagnostyka redaguje tokeny, hasło, e-mail).

## Podejścia (rozważone)

| | Opis | Za | Przeciw |
|---|---|---|---|
| **A – wybrane** | Własna integracja `tcl_sweeva`, repo `ha-tcl-sweeva`, HACS. Kod logowania przeniesiony z nemesa/ha-tcl-home-unofficial-integration (MIT, z atrybucją). | Pełna kontrola, własne wydania, prosta architektura pod jeden typ urządzenia. | Zmiany w logowaniu TCL trzeba przenosić samemu. |
| B | Dopisanie odkurzacza do integracji nemesa (PR). | Logowanie utrzymywane przez kogoś innego. | Architektura pod klimatyzatory, czekanie na merge. |
| C | Skrypt + MQTT zamiast integracji. | – | Brak config flow, gorsze UX; odrzucone. |

Wybór A – decyzja właściciela.

## Ustalenia techniczne (zweryfikowane skryptem próbnym 2026-12-01)

Źródła: `spike/spike.py`, `spike/probe.py`, rozpakowany panel RN `com.tcl.panel_robot_bigvac2000` v3.0.3.

### Logowanie (łańcuch)

1. `POST https://pa.account.tcl.com/account/login?clientId=54148614` – body z `username`,
   `password` = md5(hasło) hex, `equipment:2, osType:1, clientVersion:"4.8.1", captchaRule:2, channel:"app"`,
   nagłówki `th_platform/th_version/th_appbulid`. Sukces: `status == 1` → `token`, `refresh_token`,
   `user.username`, `user.countryAbbr`.
2. `POST https://prod-center.aws.tcljd.com/v3/global/cloud_url_get` `{ssoId, ssoToken}` →
   `cloud_url`, `device_url`, `cloud_region` (u właściciela: `eu-central-1`, `https://eu-api-prod.aws.tcljd.com`).
3. `POST {cloud_url}/v3/auth/refresh_tokens` `{userId, ssoToken, appId:"wx6e1af3fa84fbe523"}` →
   `saasToken`, `cognitoToken`.
4. `POST https://cognito-identity.{region}.amazonaws.com/` (`X-Amz-Target:
   AWSCognitoIdentityService.GetCredentialsForIdentity`), `IdentityId` = `sub` z JWT cognitoToken →
   tymczasowe klucze AWS (`AccessKeyId`, `SecretKey`, `SessionToken`, `Expiration`).
5. boto3 `iot-data` w regionie → `get_thing_shadow`, `publish`.

Odnawianie: token logowania i saasToken to JWT z `exp`/`expiredDate`; klucze AWS mają `Expiration`.
Przy wygaśnięciu – ponów od najniższego potrzebnego kroku; przy błędzie autoryzacji – pełne logowanie;
przy złym haśle – `ConfigEntryAuthFailed` (reauth flow).

### Podpisane zapytania REST

Nagłówki: `platform:android, appversion:5.4.1, thomeversion:4.8.1, accesstoken:<saasToken>,
timestamp:<ms>, nonce:<16 znaków a-z0-9>, sign: md5(timestamp+nonce+saasToken)`. Baza: `device_url`.

| Endpoint | Użycie |
|---|---|
| `POST /v3/user/get_things` `{}` | lista urządzeń; filtr `category == "RV"`; pola `deviceId`, `productKey`, `nickName`, `firmwareVersion`, `isOnline` |
| `GET /v3/device/run-log/get?device_id&product_key&offset&size` | `data.times`, `data.totalTime` [s], `data.logs[]` = `{startTime [s epoch], durationTime [s], id, params:{}}` (najnowsze pierwsze) |
| `POST /v3/thing/error-list` `{productKey}` | słownik błędów: `errorCode` ("E1", "W12"…), `errorNum` (10, 10012…), `errorDesc`, `solution[]` |
| `POST /v1/thing/status` `{deviceId}` | to samo co `reported` w shadow (zapasowe źródło) |

### Shadow (AWS IoT, `thingName = deviceId`)

`state.reported`:

| Pole | Znaczenie |
|---|---|
| `cleaningMode` | 0 auto, 1 spot, 2 edge, **3 powrót do bazy, 4 czuwanie/pauza** (3/4 – wywnioskowane z logiki panelu, do potwierdzenia trybem `watch`) |
| `suctionStrength` | 0 cicho (quiet), 1 standard, 2 mocno (strong) |
| `onCharging` | 1 = w bazie / ładuje |
| `charge` | bateria % |
| `cleanTime` | zadany czas sprzątania w min, 0 = auto |
| `errorCode`, `warningCode` | listy liczb (`errorNum` ze słownika błędów); `warningCode` zawiera 1 = niski poziom baterii, 12 = brak bazy |
| `findRobot` | 1 = sygnał dźwiękowy |
| `buttonLight` | 0/1 |
| `odographNum` | `{left, right}` – znaczenie nieznane. Prawdopodobnie licznik per koło, ale nie zmienił się po ostatnim 13-min sprzątaniu, więc raczej licznik zdarzeń (zablokowania/uniesienia) niż przebieg. Do sprawdzenia trybem `watch`. |
| `selfLearnSwitch`, `otaStatus`, `authFlag` | ignorowane / diagnostyka |
| `brushStatus` | (opcjonalne) `{main, side, straine}` – godziny pozostałe; panel zapisuje je przy resecie akcesorium. U właściciela pola brak. |

Sterowanie: publikacja `{"state":{"desired":{...}}}` na `$aws/things/{deviceId}/shadow/update` (qos 1)
– tak jak w integracji nemesa. Komendy:

| Akcja HA | desired |
|---|---|
| start | `cleaningMode: 0` (auto) |
| pause / stop | `cleaningMode: 4` (potwierdzone) |
| return_to_base | `cleaningMode: 3` (potwierdzone) |
| clean_spot | `cleaningMode: 1` |
| edge (custom service / select) | `cleaningMode: 2` |
| set_fan_speed | `suctionStrength: 0/1/2` |
| locate | `findRobot: 1` |
| podświetlenie | `buttonLight: 0/1` |

**Do weryfikacji na żywo przed wydaniem:** czy sam zapis `desired` wystarcza (panel używa natywnego
`controlApi.setProperty`, którego kodu nie widzimy), oraz potwierdzenie wartości 3/4.

## Projekt integracji

### Struktura

`custom_components/tcl_sweeva/`: `api.py` (logowanie, REST, shadow – bez zależności od HA poza
przekazanym klientem httpx), `coordinator.py`, `config_flow.py`, `vacuum.py`, `sensor.py`,
`binary_sensor.py`, `button.py`, `switch.py`, `select.py`, `diagnostics.py`, `const.py`,
`manifest.json` (`requirements: boto3, PyJWT`; `iot_class: cloud_polling`), tłumaczenia `en` + `pl`.

### Config flow

E-mail + hasło → logowanie → `get_things` → wpis na konto (jedno konto = jeden wpis, wszystkie
urządzenia `RV` z konta jako urządzenia HA). Reauth przy złym haśle. Opcje: interwał odświeżania
(domyślnie 30 s, min 15 s).

### Koordynatory

- **Stan** (co 30 s): shadow `reported` każdego robota + `isOnline` z `get_things` (rzadziej, np. co 10 min).
- **Historia**: `run-log` przy starcie, po przejściu ze sprzątania do bazy/czuwania i raz na godzinę.
- **Słownik błędów**: raz po starcie (i cache).
- Po wysłaniu komendy – szybkie odświeżenie stanu po ~2 s.

### Encje (na robota)

- `vacuum` – aktywność: `cleaning` (mode 0/1/2), `returning` (3), `docked` (`onCharging==1`),
  `paused`/`idle` (4 poza bazą), `error` (niepusty `errorCode`). Fan speeds: quiet/standard/strong.
  Bateria w atrybutach/sensorze.
- `sensor`: bateria (%), ostatnie sprzątanie – start (timestamp), czas trwania (min), program;
  liczba sprzątań, łączny czas sprzątań (h); błąd (opis), ostrzeżenie (opis);
  szczotka główna / boczna / filtr – pozostałe godziny (+ % w atrybucie);
  `odographNum` lewy/prawy (diagnostyczne, domyślnie wyłączone).
- `binary_sensor`: w bazie/ładuje; problem (error).
- `button`: reset szczotki głównej / bocznej / filtra; znajdź robota.
- `switch`: podświetlenie przycisku.
- `select`: moc ssania; tryb sprzątania (auto/spot/edge) jako wygodny start trybu.

### Program ostatniego sprzątania

Chmura nie zapisuje programu w historii (`params: {}`). Integracja zapamiętuje `cleaningMode`
i `suctionStrength` w chwili wykrycia startu (przejście w mode 0/1/2) w `Store` HA, a po
pojawieniu się nowego wpisu w `run-log` przypisuje go do tego wpisu. Gdy start nastąpił poza
obserwacją (HA był wyłączony) – program „nieznany”.

### Akcesoria

Żywotność wg panelu: szczotka główna 300 h, boczna 200 h, filtr 150 h.
Pozostało = żywotność − (`totalTime` z run-log − `totalTime` w chwili resetu) / 3600.
Stan resetów (totalTime przy resecie) w `Store` HA. Pierwsza instalacja: punkt odniesienia = 0
(cały dotychczasowy czas liczy się jako zużycie – zgodnie z tym, że akcesoriów nigdy nie resetowano).
Reset dodatkowo zapisuje `brushStatus` do shadow (`desired`+`reported`), tak jak panel, żeby
aplikacja TCL pokazywała to samo.

## Wynik testu na żywym robocie (2026-12-01) – ZALICZONY

`spike/live_test.py`, potwierdzone fizycznie przez właściciela:
- Publikacja `{"state":{"desired":{...}}}` na `$aws/things/{id}/shadow/update` działa dla wszystkich
  komend; `reported` zmienia się po ~3 s.
- `cleaningMode`: 0 = start/wznowienie auto, **3 = powrót do bazy** (po dokowaniu robot sam ustawia 4
  i `onCharging: 1`), **4 = pauza/postój** (poza bazą `onCharging: 0`).
- `findRobot: 1` → robot sam wraca do 0 po kilkunastu s. `buttonLight`, `suctionStrength` działają.
- `desired` jest utrzymywany jako pełna kopia `reported`; `delta` zawsze `null` → **nie trzeba czyścić
  `desired`** po komendzie.
- `odographNum` nie zmienił się przez 2 min jazdy → to nie przebieg; zostaje jako diagnostyka.
- Nie testowano: tryby 1 (spot) i 2 (edge), zapis `brushStatus`. W v1 reset akcesoriów tylko w HA
  (bez zapisu do shadow); spot/edge wystawione, ale oznaczone w README jako nieprzetestowane do
  czasu potwierdzenia.

Stan aktywności dla encji `vacuum`: mode 0/1/2 → `cleaning`; 3 → `returning`; 4 + `onCharging` 1 →
`docked`; 4 + `onCharging` 0 → `paused`; niepusty `errorCode` → `error`.

## Bramka: test na żywym robocie (wykonana – patrz wyżej)

Zanim powstaną encje sterujące, skrypt testowy (rozszerzenie `spike/`) na prawdziwym robocie:
1. `watch` w tle; wysłanie `desired` po kolei: `findRobot:1`, `cleaningMode:0` (start auto),
   `cleaningMode:4`, `cleaningMode:0`, `cleaningMode:3`, `suctionStrength` zmiana, `buttonLight` przełączenie.
2. Obserwacja: czy robot reaguje; jakie `reported` przychodzą; co dzieje się z blokiem `desired`
   (czy robot/chmura go czyści, czy zostaje delta); wartości 3/4; zachowanie `odographNum` w trakcie jazdy.
3. Zapis `brushStatus` do `desired`+`reported` – czy chmura przyjmuje i czy aplikacja TCL pokazuje nową wartość.
   Jeśli nie – reset akcesoriów tylko po stronie HA (bez zapisu do shadow).

Wynik decyduje: (a) zapis `desired` działa → projekt jak niżej; (b) nie działa → wstrzymanie
i analiza natywnej ścieżki `controlApi.setProperty`/`invokeService` aplikacji TCL Home (nowa decyzja projektowa).

## Decyzje wykonawcy (po przeglądzie, do skorygowania przez właściciela)

- **Komendy:** wysyłane tylko zmieniane klucze w `desired` (bez czyszczenia – patrz wynik testu).
- **Mapowanie błędów:** wartość z `errorCode`/`warningCode` dopasowywana do słownika po `errorNum`
  (najpierw `== v`, potem `== 10000+v`, potem `== 1000+v`); `warningCode` 1 = niski poziom baterii
  (z logiki panelu, brak w słowniku); nieznany kod → „Kod N”.
- **Łączny czas pracy dla akcesoriów:** integracja nie polega na `totalTime` z chmury jako liczniku
  dożywotnim – sama sumuje `durationTime` nowych wpisów `run-log` (po `id`) w `Store`. Pierwsza
  instalacja: baza = `totalTime` z chmury.
- **Reset w aplikacji TCL:** jeśli w shadow pojawi się/zmieni `brushStatus` (nowszy timestamp niż
  ostatni reset w HA), HA przyjmuje go jako prawdę: pozostało = `brushStatus.<x>` godzin od tej chwili.

## Publikacja (decyzja właściciela 2026-12-01)

Integracja ma być publiczna: repo `iwanstudio/ha-tcl-sweeva` na GitHubie, a docelowo
w **domyślnym katalogu HACS** (PR do `hacs/default`), żeby inni mogli z niej korzystać. Konsekwencje:

- Repo publiczne z opisem, tematami (`home-assistant`, `hacs`, `tcl`, `robot-vacuum`), README po
  angielsku (instalacja, konfiguracja, lista encji, znane ograniczenia, atrybucja MIT dla nemesa),
  `LICENSE` (MIT), `hacs.json`.
- CI: `hassfest` + `hacs/action` muszą przechodzić; testy w CI.
- Wydania przez GitHub Releases (SemVer, `version` w `manifest.json` zgodne z tagiem).
- Ikona/logo marki wg aktualnych wymagań HACS/HA (sprawdzić przy zgłoszeniu – np. wpis w
  `home-assistant/brands`).
- Tłumaczenie `en` jako podstawowe, `pl` dodatkowo.
- Inne modele Sweeva (1000, 6000, 6500…) mogą mieć ten sam backend: integracja obsługuje każde
  urządzenie `category == "RV"`, a README jasno mówi, że testowano tylko na Sweeva 2000.
- Fixture'y testowe i diagnostyka bez danych właściciela (deviceId, e-mail, tokeny – zanonimizowane).
- Zgłoszenie do HACS i każde publiczne wydanie – dopiero po potwierdzeniu właściciela; repo może
  pozostać prywatne/robocze do pierwszej działającej wersji.

## Pozostawione wykonawcy

Szczegóły struktury kodu, testy (pytest + `pytest-homeassistant-custom-component`, z nagranymi
odpowiedziami z `spike/out/` jako fixture'ami – po usunięciu identyfikatorów), ikony, nazwy encji,
obsługa limitów zapytań, CI (hassfest + HACS validate), README.
