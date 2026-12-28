# Atlas a AFI v labe

## Pripojenie

Bez súboru `.runtime/afi.yaml` je AFI vypnuté. Na izolovanej VM Atlasu s touto
verziou kódu vlož do `/opt/aricoma-atlas/.runtime/afi.yaml` jeden riadok.
Príklad používa dokumentačnú adresu, nahraď ju adresou lab AFI.

```yaml
ip: 192.0.2.77
```

Atlas používa HTTPS na porte 443. IP musí byť v certifikáte uvedená ako
IP SAN. Inštalátor AFI 0.6.0 predvolene generuje certifikát pre DNS meno.
Vtedy v poli `ip` použi toto DNS meno dostupné z VM aj z kontajnera backendu.
Nepridávaj schému ani cestu. Pre internú CA ulož overený verejný PEM
do `.runtime/afi-ca.pem`. Súkromný kľúč patrí výlučne na AFI.
Súbory musia byť čitateľné pre používateľa `atlas`. Backend dostane CA
iba na čítanie. Overenie TLS a mena servera je povinné.

1. Na AFI skontroluj `/api/v1/health` a `/api/openapi.json`. Atlas vyžaduje
   `status=ok`. Verzia je informatívna. Na čítanie aj zápis stačí jeden klient
   s **Catalog read + Atlas Discovery write**. V takom prípade použi rovno
   konfiguráciu s `discovery_enabled: true` a príkaz `set discovery` uvedené nižšie.
   Pre klienta s právom iba na čítanie použi `set read`.
2. V **Managed Catalog** over pilotné modely. V **Data sources** na AFI spusti
   **Test** a **Sync now** pre Cisco Software, Cisco EoX, F5OS-A a F5 BIG-IP.
   Skontroluj konkrétne PID, preskočené položky a čas posledného úspechu.
   Atlas tieto administrátorské operácie nespúšťa.
3. Na už nainštalovanej VM aktualizuj politiku OpenBao. Pri novom nasadení ju vytvorí
   bootstrap. Nasledujúce príkazy sú určené pre lab s aktualizovaným `atlasctl`.
   `deploy` zosúlaďuje celý stack. Konfigurácia AFI sa načíta pri príprave backendu.

```bash
cd /opt/aricoma-atlas
sudo atlasctl openbao reconcile-runtime
sudo atlasctl integrations afi set read
sudo atlasctl deploy
```

4. V **Operator tools → AFI · Test connection** očakávaj `Health OK`,
   `Read OK`, `Discovery off`. Operátorský endpoint `POST /api/integrations/afi/test`
   kontroluje health a oprávnenia cez `me`. Nevytvára pozorovania.
   Pri vypnutej integrácii nevykoná žiadne volania AFI.

## Prvý beh na reálnych zariadeniach

Použi samostatného lab tenanta s povolenými zariadeniami a platnými profilmi Atlasu.
Pred spustením over inventár, SSH host keys, VPN a rozsah tenanta. Existujúca
inventarizácia Atlasu môže doplniť prázdne sériové číslo v NetBoxe aj pri vypnutom
zápise do AFI.

1. Pre každý cieľ vyber `identity` alebo `full_collection`. V **Profylaxia**
   vyber iba lab tenanta a spusti zber. Pre štandardné Cisco kontroly musí byť
   k dispozícii úspešná identita vrátane overeného PID a sériového čísla.
2. Po dokončení behu počkaj na samostatný výsledok AFI. V **Browse reports →
   Overview** a TXT porovnaj inštalovanú verziu s CLI. Pri Cisco skontroluj
   odporúčania a zdroj `cisco-eox` podľa dostupnosti údajov v AFI. Dátum
   synchronizácie zdroja a čas lookupu sú rôzne údaje.
3. Skontroluj, že `Discovery` je `OFF`, AFI nezaznamenalo nový zápis, raw JSON
   ani týždenné logy neobsahujú doplnok AFI a počet kontrol sa nezmenil.
4. Pre izolovaný test zápisu použi API klienta `atlas-discovery-lab`
   s **Atlas Discovery write**. Zápis môže aktivovať model a meniť
   `first_seen` a `last_seen`. Do rovnakého súboru doplň druhý riadok.

```yaml
ip: 192.0.2.77
discovery_enabled: true
```

```bash
sudo atlasctl integrations afi set discovery
sudo atlasctl deploy
```

5. Zopakuj **Test connection** a beh. Očakávaj `Discovery OK`. Over zhodu ID
   modelu v registrácii a lookupe. Pridaj druhé zariadenie rovnakého modelu
   a verzie. V AFI cez Swagger s čítacím tokenom over
   `GET /api/v1/discovery/models/{model_id}/versions`. Očakávaj jednu dvojicu
   platformy a verzie, zachovanie prvého merania a posun posledného iba pri novšom
   meraní. V jednom behu Atlas zapisuje iba najstarší a najnovší čas skupiny.
6. V izolovanom labe dočasne zneprístupni AFI, zopakuj úspešný zber a over
   výsledky Atlasu. Nedostupnosť sa má prejaviť iba v doplnku AFI.
   Pri otvorení starého reportu Atlas nevolá AFI.

| Platforma | Požadovaný dôkaz pri zbere |
| --- | --- |
| IOS-XE | Jedno šasi z `show inventory`, zhoda s NetBoxom a verzia IOS-XE z `show version`. Vyskúšaj aj C9500-48Y4C a C9200L-24T-4X. Nejednoznačný stack sa preskočí. |
| NX-OS | Overené šasi a verzia NX-OS vrátane prípony, napr. `10.3(5)M`. PID Nexus sám nestačí. |
| BIG-IP Tenant | Spusti Identity alebo Full Collection. V kompletnom výstupe over Product BIG-IP a Version zo `show sys version`, Name BIG-IP Tenant v sekcii Platform a Host platform name v bloku host_platform typu chassis zo `show sys hardware`. Pri C131 očakávaj v GUI a TXT Hardware platform F5 C131, Discovery READ_ONLY a výsledok lookupu aj pri chýbajúcom sériovom čísle alebo konflikte hostname. V JSON over `deployment=Tenant` a prázdne `registrations`. V AFI skontroluj, že tenant nevytvoril discovery zápis. Pri `unverified_pairing` publikovaná verzia nepotvrdzuje kompatibilitu. |
| BIG-IP s overeným šasi | Discovery vyžaduje jednoznačný model a sériové číslo z `show sys hardware` zhodné s evidenciou v NetBoxe a úspešné kontroly identity. |

Výsledok je v `.runtime/prophylaxis/runs/<UUID>/result.json` pod `afi.devices`
podľa lokálneho ID zariadenia, v `report-data.json` a `report.txt`.
Na kontrolu bez vypísania názvov, adries a sériových čísel použi na VM
nasledujúci príkaz so skutočným UUID behu.

```bash
cd /opt/aricoma-atlas
sudo -u atlas .venv/bin/python - UUID_BEHU <<'PY'
import json, sys, uuid
from pathlib import Path
run = json.loads((Path(".runtime/prophylaxis/runs") / str(uuid.UUID(sys.argv[1])) / "result.json").read_text())
afi = run.get("afi") or {}
print(run["status"], afi.get("status", "OFF"), afi.get("reason", ""))
for row in afi.get("devices", {}).values():
    for key in ("lookup", "followup"):
        if key == "followup" and key not in row:
            continue
        result = row.get(key, {})
        data = result.get("data", {})
        print(row["platform"], row.get("installed", "-"), row.get("discovery", "-"),
              key, row.get("reason", result.get("status")), data.get("installed_compatibility", "-"))
        if data:
            assert data["installed"] == row["installed"] and data["platform"] == row["platform"]
            assert all(x["model_id"] == data["model"]["id"] for x in row["registrations"])
PY
```

## Hodnotenie firmvéru od AFI 0.7.0

Atlas používa existujúci `POST /api/v1/catalog/lookup`. Verzie vyhodnocuje AFI
nad uloženým katalógom. Atlas nespúšťa synchronizáciu ani aktualizáciu zariadenia.
Tokeny a oprávnenia ostávajú rovnaké. Staré odpovede bez `evaluation` sa
zobrazia bez štítku hodnotenia.

V **Browse reports → Overview → Aricoma Firmware Intelligence** porovnaj
**Installed** s CLI a **Installed (normalized)** s hodnotou z AFI.
Napríklad presná zhoda pre `10.4(5)` a `NXOS-10.4(5)` môže byť záporná,
pričom AFI po normalizácii potvrdí odporúčanú verziu. Prípona buildu je významná.
**Latest in train** patrí k vetve zariadenia. **Latest known (all trains)**
uvádza globálnu verziu podľa **Basis / coverage**.

| Hodnotenie AFI | Interpretácia |
| --- | --- |
| `RECOMMENDED` | Zhoda s odporúčaním má prednosť aj pri novšom vydaní. |
| `UP_TO_DATE` | Najnovšia známa verzia v aktuálnej vetve. Zhoda s odporúčaním sa uvádza zvlášť. |
| `UPDATE_AVAILABLE` | Existuje vyššia porovnateľná verzia v rovnakej vetve. Cestu aktualizácie treba overiť. |
| `UNKNOWN` | Pozri **Reason**. Pri `stale_inventory` sú verzie iba informatívne. |

Úspešný lookup môže vrátiť `UNKNOWN`. Iba `NO_DATA` plánuje ďalšie čítanie
po 15 minútach. Report ponechá obe hodnotenia aj časy v samostatných sekciách
`lookup` a `followup`. Hodnotenie nemení výsledok profylaxie.

## Syntetický smoke test z backendu Atlasu

Použi pôvodný súbor `scripts/atlas_afi_smoke.py` z repozitára
`aricoma-firmware-intelligence` pri revízii `01356ee`. Cestu v prvom príkaze
prispôsob umiestneniu kópie na VM. Príkazy predpokladajú internú CA.
Pri systémovej dôvere vynechaj `--ca /run/secrets/afi-ca.pem`.

```bash
cd /opt/aricoma-atlas
sudo docker compose -f .runtime/backend/docker-compose.yml -p atlas-backend exec -T backend \
  sh -c 'cat > /tmp/atlas_afi_smoke.py' < /path/to/atlas_afi_smoke.py
sudo docker compose -f .runtime/backend/docker-compose.yml -p atlas-backend exec backend \
  python /tmp/atlas_afi_smoke.py https://192.0.2.77 --ca /run/secrets/afi-ca.pem
```

Skript si token vypýta skryto. Predvolene overuje štyri prípady iba čítaním.
Pre samostatné F5 pridaj `--case bigip --case host`. Len na jednorazovom
lab AFI pridaj `--lab-write` s dočasným zápisovým klientom. Tento režim
zapisuje syntetické merania, kontroluje presný replay a unikátnosť verzií.
Po skúške zruš dočasného klienta v AFI.

## Prevádzkové hranice

- `set` kontroluje health a druh klienta pred uložením. Rovnaký príkaz slúži
  na rotáciu. Po úspešnom teste zruš starý token v AFI. Zmena adresy vyžaduje
  opätovné spárovanie. `sudo atlasctl integrations afi clear discovery`
  alebo `clear read` uloží prázdnu aktuálnu verziu KV. Staršie verzie môžu
  zostať v OpenBao a token treba zrušiť aj v AFI.
- Platný samostatný token `read` má pri čítaní prednosť. Ak chýba alebo
  AFI odpovie na overenie čítacieho tokenu HTTP 401, Atlas overí a použije
  `discovery` aj na čítanie. Samotné uloženie tokenu nepovolí zápis.
  Pre návrat na čítanie odstráň `discovery_enabled` alebo nastav `false`.
  Pre úplné vypnutie nastav `enabled: false`. Zmeny súboru aplikuj cez deploy.
  V prostredí mimo Compose majú rovnaký účel `ATLAS_AFI_ENABLED`,
  `ATLAS_AFI_DISCOVERY_ENABLED`, `ATLAS_AFI_BASE_URL` a `ATLAS_AFI_CA_FILE`.
- Volania bežia v backende po ukončení skupín VPN a uložení výsledku.
  Timeout pripojenia je 3 s, čítania 10 s. Pri prechodných chybách klient
  opakuje volanie najviac dvakrát. Pri `Retry-After` nad 30 s pokus ukončí.
  Presmerovania nesleduje. Do AFI posiela iba výrobcu, model, platformu a verziu.
  Zápis navyše obsahuje `source=atlas` a čas merania.
- Pri 404 alebo prázdnom inventári ostane stav „údaje zatiaľ nedostupné“.
  Jedno ďalšie čítanie po 15 minútach doplní `followup` vedľa pôvodného výsledku.
  Fronta a časovače sú v pamäti backendu. Reštart preruší čakajúce úlohy.
  Po prerušení spusti nový zber. Historický záznam sa automaticky neprepisuje.
- Historické odporúčanie nie je aktuálny cieľ aktualizácie. Chýbajúci EoX
  nedokazuje ukončenie podpory. Build a CLI zostávajú v Atlase.

## Dôkazy z vývoja

**Fakt · vysoká istota pre lokálne testy.** Východiskom je Atlas `32c9b68`
a lokálne OpenAPI AFI 0.6.0 z revízie `01356ee`. Testy používajú syntetické dáta.
Živé API, OpenBao na VM, GUI v prehliadači a reálne zariadenia zostávajú neoverené.

| Platforma | Dôkaz | Discovery a replay | Lookup | Report | Výpadok 503 |
| --- | --- | --- | --- | --- | --- |
| IOS-XE | Mock CLI a HTTPS | OK | OK | Beh a TXT OK | OK |
| NX-OS | Mock CLI a HTTPS | OK | OK | Beh a TXT s údajmi AFI OK | OK |
| BIG-IP | Mock CLI a HTTPS | OK | UNKNOWN, unverified_pairing | Beh a TXT OK | OK |
| F5OS-A | Syntetický HTTPS mock | OK | CONFIRMED pre testovacie dáta | Projekcia údajov OK, bez zberu hostiteľa | OK |

Kontroly sú v [test_afi_integration.py](../tests/test_afi_integration.py).
Pôvodný smoke skript prešiel proti dočasnému HTTPS mocku na loopbacku.
Príkazy pre regresnú sadu spusti v prostredí s nainštalovanými závislosťami Atlasu.

```bash
python -m unittest discover -s tests -p test_afi_integration.py -v
python -m unittest discover -s tests
node --check atlas/static/app.js
bash -n bin/atlasctl
git diff --check
```

Anonymizovaný výber z úspešného testu na macOS s Pythonom 3.14
bez natívneho modulu `ansible-pylibssh` je uvedený nižšie.

```text
Ran 803 tests in 23.564s
OK
Atlas HTTPS mock OK, unknown CA and wrong SAN rejected
iosxe discovery + replay OK
nxos discovery + replay OK
bigip discovery + replay OK
host discovery + replay OK
```
