# Atlas – F5 BIG-IP TMOS

Rozšírenie zberu na vetve `feat/F5-NXOS` vychádza z revízie `39a7a1d`. Cieľom je účet Auditor s TMSH ako prihlasovacím shellom na TMOS 17.5.1.11. F5OS-A je mimo rozsahu.

## Overené fakty o implementácii

- NetBox poskytuje aktívne zariadenia s `profylaxia_enabled=true`. `DeviceFactsRunService` vyberie režim z `profylaxia_checks`, zoskupí zariadenia podľa existujúcich VPN priradení a pre každý záznam zavolá samostatný zber. HA rola do výberu nevstupuje. Obaja členovia potrebujú v NetBoxe stav active a vlastnú manažmentovú IP.
- Katalóg [catalog/platforms.yaml](../../catalog/platforms.yaml) už obsahuje `f5-big-ip-tmos`. V [registri](../../atlas/prophylaxis/platforms.py) zodpovedá profilu SSH/22, ID kolektora je `f5_raw`, modul `atlas_f5_tmsh`, pole driver v exporte `f5_bigip`. Nová platforma nevzniká.
- [OpenBao](../../atlas/services/openbao.py) poskytuje username a password z KV mountu `atlas`, cesta `devices/credentials/<manufacturer.slug>/<credential_profile>/prophylaxis`. Heslo nepatrí do NetBoxu, príkazového riadka ani do reportu.
- [Backend](../../atlas/prophylaxis/ansible_backend.py) spúšťa Ansible Runner, playbook `automation/playbooks/run_check.yml` a rolu `atlas_check`. Cisco a Aruba používajú aj network_cli, FortiOS má HTTPAPI a lokálny SSH modul, Gaia používa lokálny Clish modul. F5 preberá lokálny spôsob spustenia a chránený súbor výsledku z FortiOS. Zariadenie nepotrebuje Python, Bash, sudo ani PTY.
- Statický VPN kolektor v zdieľanom sieťovom priestore workera používa rovnaký backend cez [collector_app.py](../../atlas/vpn/collector_app.py). Deploy sprístupní existujúci súbor známych kľúčov iba na čítanie. F5 vždy vyžaduje overenie kľúča. Neznámy alebo zmenený kľúč zastaví spojenie.
- [Modul](../../automation/library/atlas_f5_tmsh.py) otvorí jeden SSH transport, pre každý príkaz nový kanál, číta stdout aj stderr, kontroluje EOF a exit status. Po chybe pokračuje, ak je transport aktívny. Žiadny automatický reconnect, telnet ani zmena nastavení BIG-IP.
- [Ukladanie](../../atlas/prophylaxis/run_store.py) zachová interný podklad pre UI v `sites/`. Vedľa neho vznikne [export](../../atlas/prophylaxis/raw_export.py) v `raw_cli/` podľa dodanej vzorky `atlas_schema 3.json`, vždy len pre F5 daného tenantu a lokality. Prístup vyžaduje rovnakú autorizáciu ako pôvodné stiahnutie. Export neobsahuje parserové polia. Staršie kolektory sa nemenia na nový formát.

## Voľba transportu a dôkazy

**Fakt, vysoká istota pre lokálny test.** Na simulátore 127.0.0.1 prešiel cez Ansible Core 2.21.5 aj pokus s `ansible.builtin.raw`, vypnutým PTY a OpenSSH ControlMaster. Server dostal presne `show sys version`. Tento pokus overil jeden príkaz. Reuse cez OpenSSH na BIG-IP nebol overený. Nasadený zoznam [kolekcií](../../automation/collections/requirements.yml) F5 neobsahuje.

**Rozhodnutie, stredná istota pre BIG-IP.** Lokálny modul s existujúcim Paramikom 4.0.0 kontroluje hranice výstupu počas čítania a nedáva obsah CLI do Runner udalostí. Nevýhodou je vlastná detekcia chýb a stránkovania. Priestor na porovnanie poskytujú [Paramiko Channel 4.0](https://docs.paramiko.org/en/4.0/api/channel.html) a [SSHClient 4.0](https://docs.paramiko.org/en/4.0/api/client.html).

**Lokálne overenie.** V prostredí Python 3.14 na macOS s Ansible Runner 2.4.3 prijal simulátor 50 sekvenčných príkazov cez jediné SSH spojenie. Po syntaktickej chybe s návratovým kódom 0 zber pokračoval. Simulátor vrátil 900 007 bajtov certifikátov, 1 400 000 bajtov LTM výstupu, log nad limitom aj prázdny log. Testovacie prostredie vynecháva ansible-pylibssh. Úplnosť výstupu skutočného TMOS vyžaduje samostatný test.

## Rozsah príkazov

`identity` vykoná iba `show sys version`, `list sys global-settings hostname`, `show sys clock` a `show sys hardware`. Pri výbere oboch režimov má prednosť `full_collection`. Zoznam [FULL](../../automation/library/atlas_f5_tmsh.py) obsahuje 43 diagnostických príkazov vrátane identity, provisioningu, siete, HA, LTM, SSL profilov, partícií a certifikátov. Rekurzívne príkazy začínajú v koreni. Príkazy nemenia nastavenia zariadenia ani stránkovanie.

### Manuálne overenie siete na TMOS 17.5.1.11

Podľa dodaných výsledkov CLI má každý príkaz nasledujúci stav. Stav overenia je nezávislý od výsledku konkrétneho behu Atlasu.

| Príkaz | Manuálne overenie |
| --- | --- |
| `list sys dns` | Overený |
| `list sys ntp` | Overený |
| `list sys management-ip` | Opravený modul na sys, úspešný výstup nepotvrdený |
| `list sys management-route` | Opravený modul na sys, úspešný výstup nepotvrdený |
| `show net interface` | Nepotvrdený |
| `show net trunk` | Nepotvrdený |
| `list net trunk` | Nepotvrdený |
| `show net route` | Nepotvrdený |
| `show net arp` | Nepotvrdený |
| `cd /; list net vlan recursive` | Nepotvrdený |
| `cd /; list net self recursive` | Nepotvrdený |
| `cd /; list net route-domain recursive` | Nepotvrdený |

### Browse reports pri Full Collection

- **System Health** uvádza aktuálne CPU, pamäť, swap a nastavenie NTP. [Overenie prístupu](f5-access.md) eviduje chýbajúce merania.
- **HA Status** ukazuje rolu, ConfigSync, traffic groups a počet správ o dokončení synchronizácie. Stav mimo Active/Standby alebo In Sync vyžaduje kontrolu.
- **Certificates** porovnáva čas expirácie objektu s časom začiatku zberu v UTC. Používa hranice 30, 60 a 90 dní. Pri bundle je to hodnota objektu.
- **Pool Stability** počíta správy podľa poolu a člena. Aspoň dve správy up aj dve down označia možné opakované výpadky. Viac procesov TMM môže hlásiť ten istý jav. Počty správ preto neurčujú počet výpadkov.
- **Weekly Logs** zoskupí zhodné maskované správy podľa kategórie a úrovne. Uvádza počet, prvý a posledný čas. Zobrazuje najviac 100 opakovaných skupín. Agregácia má limit 20 000 skupín správ a 10 000 cieľov. Ostatné tabuľky sprístupňujú na vyhľadávanie prvých 500 riadkov.

TXT uvádza súhrnné metriky. Formát exportu JSON zostáva zachovaný.
Pri novom zbere sa pred uložením maskuje aj hodnota cookie. Historické súbory vrátane ZIP môžu stále obsahovať citlivé údaje. Uchovávať ich v obmedzenom úložisku a pred zdieľaním anonymizovať.

### Týždenné logy

Pri novom plnom zbere TMSH filtruje každú zo siedmich kategórií pred prenosom.
Výraz kontroluje pozíciu závažnosti za časom. Na zariadení bol overený LTM,
ostatné kategórie používajú rovnaký formát s vlastným názvom. Ak TMSH výslovne
odmietne filter, Atlas zopakuje iba príslušnú kategóriu raz bez grep, s rovnakým
168-hodinovým rozsahom. Uplatní sa rovnaký limit 10 MiB a Atlas vyfiltruje
úrovne 0–4 a vybrané LTM notice pred uložením reportu. Weekly Logs a manifest označia opakovanie
poľom `filter_fallback`. JSON obsahuje skutočný príkaz druhého pokusu.
Pri chybe spojenia, oprávnení, dátumu alebo všeobecnej chybe TMSH sa dotaz
neopakuje. Počty v Atlase sa vzťahujú len na
prijaté riadky. Staršie reporty používajú pôvodný príkaz s filtrom 0–4 alebo bez filtra.

Pri novom plnom zbere Atlas po prijatí a maskovaní CLI uloží syslog udalosti
úrovní 0–4 (Emergency, Alert, Critical, Error, Warning). Rozhoduje hlavička
záznamu. Pri LTM politika `0-4+ltm-events` zachová aj vybrané notice pre zmeny stavu poolov, členov, nodov, monitorov, HA a ConfigSync. Počet prijatých notice zahŕňa aj vybrané správy v `selected_notice`. Ostatné udalosti úrovní 5–7 a riadky bez rozpoznanej úrovne vrátane samostatných
pokračovaní správ sa zahodia pred uložením reportu. Filter nemení nastavenie
zariadenia ani staršie reporty. JSON, samostatný log a ZIP obsahujú rovnaký
filtrovaný výstup. Weekly Logs a manifest uvádzajú počty podľa úrovní pred
limitom reportu. `filtered_out` znamená, že príkaz vrátil len nižšie priority.
`unclassified` upozorňuje na nerozpoznané riadky pri prázdnom výsledku.
Skrátenie na strane zariadenia alebo prenosu môže ovplyvniť úplnosť.

Pri plnom zbere sa pridá sedem príkazov pre `ltm`, `messages`, `kernel`, `tmm`, `daemon`, `audit` a `security`. Príklad formátu pre TMSH je `show sys log daemon range 12/16/2026:18:39:50--12/9/2026:18:39:50 | grep -E "^[ ]*daemon +[0-9-]+ +[0-9:]+ +(emerg|alert|crit|err|warning|warn) "`. Backend od začiatku behu v UTC odpočíta presne 168 hodín. Koniec a začiatok prevedie osobitne do časového pásma lokality. V NetBoxe nastav **Site → Time zone** podľa hodín TMOS a over dostupnosť údajov IANA v kontajneri Atlasu. Pri chýbajúcej alebo neplatnej zóne, prípadne nejednoznačnej lokálnej hodine počas zmeny času, Atlas zber logov preskočí a uvedie dôvod. Ostatné diagnostické príkazy pokračujú.

V **Browse reports** vyber beh, lokalitu a člena HA. Karta **Weekly Logs** ukazuje stav všetkých siedmich príkazov a ponúka samostatné súbory, manifest a ZIP za zariadenie. ZIP obsahuje len dostupné logy a manifest. Úspešný príkaz s nulovým výstupom vytvorí nulový súbor (`empty_output`). Neúspešný príkaz bez výstupu má iba záznam v manifeste. Pri dosiahnutí limitu zostáva bezpečný obsah po posledný celý riadok, stav `truncated` a chyba `output_limit_exceeded`. Údaje z JSON po dekódovaní reťazca `raw_cli` a obsah súboru v UTF-8 musia byť rovnaké. Maskovanie tajomstiev prebieha pred zápisom.

Hlásenie `No log message found that matches query. File may be empty` ostáva v `raw_cli` aj v súbore so stavom príkazu `success`. Manifest ho označí ako `no_matches`. V dodanom teste ho vrátili kernel a TMM. Ostatných päť kategórií vrátilo záznamy. Historické záznamy TMM z 29. októbra neurčujú dátum poslednej udalosti ani retenčnú dobu. Prázdny výsledok za 13. až 20. december nepotvrdzuje neprítomnosť udalostí.

Manifest uvádza spoločný požadovaný interval a pásmo v `collection_window`, príkaz a stav pre každý súbor zvlášť. Pri rozpoznaných časových značkách (`records_observed`) uvádza prvú a poslednú v poradí výstupu bez doplnenia roka. Nerozpoznaný výsledok zostáva `unknown`. Pokrytie intervalu zostáva neoverené. Ani úspešný prenos certifikátov cez SSH bez PTY nedokazuje úplnosť logov. Diagnostika stderr ostáva oddelená v dočasnom výsledku modulu. Ak samotné hlásenie o chýbajúcich záznamoch prišlo len na stderr, Atlas ho zachová aj ako výsledok dotazu.

Adresár behu obsahuje spoločný index `logs/manifest.json` a priečinky `logs/<netbox_device_id>/` so súbormi a vlastným `manifest.json`. ID bráni kolíziám mien. Spoločný index zostáva na VM. Retencia je rovnaká ako pri reporte. Pri plánovaní úložiska zohľadni viac kópií logov a dočasné súbory. Skontroluj voľnú kapacitu aj limity kontajnerov. Obsah môže zahŕňať interné IP adresy, mená, auditné udalosti a ďalšie dôverné údaje.

## Nasadenie na schválenom laboratórnom Atlase

Po prenesení schválených zmien do inštalácie obnov backend aj VPN kolektory z tej istej revízie. Pri staršom kolektore nemusí fungovať prenos časového rozsahu. Skontroluj nastavenie časovej zóny, prístupové práva Auditor a SSH odtlačky oboch členov HA.

Offline testy z koreňa checkoutu v prostredí s nainštalovanými requirements aplikácie. Testy nevolajú zákaznícke zariadenia.

```bash
PYTHONPATH=tests python3 -m unittest tests/test_ansible_backend.py tests/test_backend_runtime.py tests/test_f5*.py tests/test_checkpoint*.py tests/test_cisco*.py tests/test_forti*.py tests/test_prophylaxis*.py tests/test_vpn*.py
```

Pre dynamický Check Point SNX použi namiesto zdieľaného súboru nižšie [samostatný súbor pre tenanta](../checkpoint-snx.md#f5-collector-host-keys).

Pred nasadením zastav plánované zbery v labáku. `atlasctl deploy` znovu vytvára aj VPN kontajnery. Over odtlačok hostiteľského kľúča voči nezávislému dôveryhodnému zdroju. Do súboru vlož iba overený záznam OpenSSH pre konkrétnu IP. Zachovaj ostatné záznamy. V prípade prekrývajúcich sa zákazníckych IP s rôznymi kľúčmi použi izolované lab prostredie. Zdieľaný súbor nerozlišuje tenantov.

```bash
cd /opt/aricoma-atlas
read -r -p 'Management IP BIG-IP: ' F5_IP
sudo mkdir -p .runtime/oxidized/ssh
sudoedit .runtime/oxidized/ssh/known_hosts
sudo ssh-keygen -F "$F5_IP" -f .runtime/oxidized/ssh/known_hosts -l
```

Pokračuj iba po zhode odtlačku. Súbor musí byť čitateľný pre UID backendu a VPN kolektora. Pri výmene súboru opäť nasaď kontajnery.

```bash
sudo atlasctl deploy
curl -fsS http://127.0.0.1:8081/api/health
curl -fsS http://127.0.0.1:8081/api/ready
```

## Manuálny test po autorizácii operátorom

**Vyber konkrétny tenant. Beh zahrnie všetky jeho aktívne zariadenia so zapnutou profylaxiou vrátane ostatných výrobcov.** V izolovanom labáku najprv skontroluj zoznam povolených zariadení, platformu, primary IP, tenant, site, výrobcu, model, credential_profile a prípadnú VPN väzbu. Vyber najskôr `identity`, po kontrole výsledku `full_collection`. Každý režim vyžaduje vlastný beh. Použi UI Run Prophylaxis alebo nasledujúci Bash na VM s predvolenou adresou API. Nevkladaj token do histórie ani nepoužívaj shell tracing.

```bash
set -eo pipefail
umask 077
cd /opt/aricoma-atlas
base=http://127.0.0.1:8081/api/prophylaxis
api="$base/runs"
atlas_request() {
  sudo awk 'NR==1 {print "Authorization: Bearer " $0}' .runtime/monitoring/operator-token |
    curl --fail --silent --show-error --header @- "$@"
}
atlas_request "$base/tenants" | jq .
read -r -p 'NetBox tenant ID: ' tenant_id
[[ "$tenant_id" =~ ^[1-9][0-9]*$ ]] || exit 1
run=$(atlas_request -X POST "$base/tenants/$tenant_id/runs" | jq -er .run_id)
echo "$run"
while true; do
  state=$(atlas_request "$api/$run" | jq -er .status)
  echo "$state"
  case "$state" in COMPLETED|PARTIAL|FAILED) break ;; esac
  sleep 5
done
atlas_request "$api/$run" | jq '.raw_reports'
read -r -p 'Názov artifact zo zoznamu pre vybranú lokalitu F5: ' artifact
[[ "$artifact" =~ ^[a-z0-9][a-z0-9.Z-]*\.json$ ]] || exit 1
out=$(mktemp -d)
atlas_request "$api/$run/reports/$artifact/download?f5=true" > "$out/f5.json"
echo "$out/f5.json"
jq '.devices[] | {hostname,collection_stats,commands:[.collection_output[] | del(.raw_cli)]}' "$out/f5.json"
```

Súbor je aj v `.runtime/prophylaxis/runs/<run_id>/raw_cli/<artifact>`. Bez parametra `?f5=true` stiahneš cez **Download JSON** export Atlas 1.0 so všetkými zariadeniami lokality aj pri starších behoch. Vytvára sa pri stiahnutí z interného reportu. **Download text report** ponecháva textový súhrn behu. Pre Cisco SMB používame označenia zo vzorky `SW`, `cisco_smb` a `s350`. Ak interný report neumožňuje určiť typ zariadenia, export uvádza `unknown`. Lokalita bez F5 exportu vráti pre tento parameter 404. Po plnom zbere over štruktúru a stiahni ZIP konkrétneho zariadenia.

```bash
jq -e '.schema_version == "1.0" and (.devices|length > 0) and all(.devices[];
  (.collection_output|length == 50) and
  (.collection_stats.successful + .collection_stats.failed == 50) and
  ([.collection_output[] | select(.command|startswith("show sys log "))] | length == 7))' "$out/f5.json"
atlas_request "$api/$run/reports/$artifact" | jq '.devices[] | {netbox_id,hostname}'
read -r -p 'NetBox device ID: ' device_id
[[ "$device_id" =~ ^[1-9][0-9]*$ ]] || exit 1
logs="$api/$run/reports/$artifact/devices/$device_id/logs"
atlas_request "$logs/logs.zip" > "$out/$device_id-logs.zip"
unzip -t "$out/$device_id-logs.zip"
unzip -p "$out/$device_id-logs.zip" manifest.json | jq .
```

Na každom členovi po autorizácii porovnaj výstup s rovnakým absolútnym intervalom z JSON. V schválenom prostredí s overeným kľúčom a priamou trasou použi nasledujúci príklad. Pri VPN izolovanej v kontajneri vykonaj kontrolu z povoleného pracoviska so zodpovedajúcim prístupom.

```bash
read -r -p 'SSH user@management-IP: ' target
read -r -p 'Rozsah koniec--začiatok z JSON: ' span
[[ "$span" =~ ^[0-9/:]+--[0-9/:]+$ ]] || exit 1
ssh -T -o StrictHostKeyChecking=yes "$target" 'show sys version'
ssh -T -o StrictHostKeyChecking=yes "$target" 'cd /; list sys file ssl-cert recursive' > "$out/manual-certs.txt"
ssh -T -o StrictHostKeyChecking=yes "$target" "show sys log ltm range $span" > "$out/manual-ltm.log"
```

Skontroluj najstarší a najnovší dostupný záznam, rotáciu, stránkovanie, rozsah partícií a SSH audit. Porovnaj okno UTC v oboch manifestoch. Neprítomnosť udalostí počas časti týždňa sama nepotvrdzuje chybu ani úplnosť.

## Obmedzenia a predpoklady

- Bez živého testu nemožno potvrdiť pokrytie rotovaných súborov, oprávnenia na všetky príkazy ani interné limity TMOS. Korektný EOF a návratový kód 0 nepotvrdzujú úplnosť histórie. Detekcia chýb a redakcia citlivých údajov sú heuristické.
- Limit diagnostiky je najviac 1 MiB na príkaz, limit logu je 10 MiB. Pri neúplnom EOF alebo stránkovaní sa obsah zahodí. Pri chybe spojenia bez vykonaného príkazu sú časy v exporte null. Maximálna veľkosť interného reportu je 256 MiB. Väčšie lokality sa delia po zariadeniach na samostatné súbory.
- SSH štandardne čaká 10 s na spojenie a 120 s na príkaz. Runner pre raw používa najmenej 900 s na úlohu. Pre F5 Full collection je predvolený limit čakania na odpoveď VPN 930 s. Zlyhanie VPN pred zberom môže vytvoriť iba chybu behu bez F5 súboru.

## Diagnostika SSH prihlásenia

**Fakt, vysoká istota pre lokálny simulátor.** Modul používa [Paramiko 4.0.0](https://github.com/paramiko/paramiko/blob/4.0.0/paramiko/auth_handler.py#L236-L265). Pri aktualizácii knižnice over aj presné texty výnimiek pre timeout a prerušenie. Atlas prenáša iba známe kódy.

| Kód | Význam |
| --- | --- |
| `ssh_auth_timeout` | Vypršal čas na overenie používateľa. |
| `ssh_auth_interrupted` | Transport sa počas overovania zatvoril alebo nastal EOF. |
| `ssh_auth_method_unsupported` | Server nepovolil použitú metódu overenia. |
| `ssh_auth_incomplete` | SSH spojenie ostalo aktívne bez úplného overenia. Príkazy sa nespustili. |
| `authentication_failed` | Server odmietol prihlásenie alebo príčinu nebolo možné rozlíšiť. Samotný kód nepotvrdzuje nesprávne heslo. |

Pred ďalším pokusom porovnaj čas behu s auditom F5 alebo AAA. V onboardingu vyber rovnaký profil, zariadenie a účel Prophylaxia. V režime **Store or update credentials in OpenBao** nechaj **Replace** vypnuté a vytvor iba dry-run s overenými údajmi. V riadku OpenBao znamená `UNCHANGED` zhodu celého záznamu, `CONFLICT` s dôvodom `credential_exists_and_differs` rozdiel aspoň jedného poľa. Režim `REUSE` hodnoty neporovnáva. Plán neaplikuj.
