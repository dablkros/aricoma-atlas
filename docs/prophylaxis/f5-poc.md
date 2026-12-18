# Atlas – F5 BIG-IP Tenant POC

Implementačný protokol k 16. 12. 2026. Východisko je lokálny checkout `feat/collectors`, revízia `d21ffc2`. Cieľom je účet s TMSH ako prihlasovacím shellom na TMOS 17.5.1.11 podľa zadania. F5OS-A je mimo rozsahu.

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

**Overenie.** Python 3.14 na macOS, Ansible Runner 2.4.3. Testy používajú simulované údaje. Lokálny SSH server prijal cez reálny Runner všetkých 11 príkazov na jedinom spojení. Pri druhom vrátil Syntax Error na stderr s rc 0. Zber pokračoval a posledný stdout obsahoval 900 007 bajtov aj koncovú značku. Na Macu sa nepodarilo zostaviť ansible-pylibssh, preto bol vynechaný iba z dočasného testovacieho prostredia. Produkčné requirements zostali pôvodné. Regresné testy nedokazujú funkčnosť živých zariadení.

## Rozsah príkazov

`identity` vykoná fázu A. `full_collection` má prednosť a vykoná A, B, C v tomto poradí. Rozsah ostáva pevný aj pri full_collection.

| Fáza | Príkazy v poradí |
|---|---|
| A | `show sys version`, `list sys global-settings hostname`, `show sys clock`, `show sys hardware` |
| B | `show sys provision`, `show sys performance system`, `show cm failover-status`, `show cm sync-status` |
| C | `show net interface`, `list auth partition`, `cd /; list sys file ssl-cert recursive` |

## Nasadenie na schválenom laboratórnom Atlase

Použi existujúcu inštaláciu s týmto kódom a nakonfigurovaným backendom. Ak je v labáku pôvodný checkout d21ffc2, prenes patch na VM a ako vlastník checkoutu použi nasledujúce príkazy iba raz.

```bash
cd /opt/aricoma-atlas
git apply --check "$HOME/atlas-f5-poc.patch" && git apply "$HOME/atlas-f5-poc.patch"
```

Offline testy z koreňa checkoutu v prostredí s nainštalovanými requirements aplikácie. Testy nevolajú zákaznícke zariadenia.

```bash
PYTHONPATH=tests python3 -m unittest tests/test_ansible_backend.py tests/test_backend_runtime.py tests/test_f5_raw.py tests/test_checkpoint*.py tests/test_cisco*.py tests/test_forti*.py tests/test_prophylaxis*.py tests/test_vpn*.py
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

Súbor je aj v `.runtime/prophylaxis/runs/<run_id>/raw_cli/<artifact>`. Bez parametra `?f5=true` stiahneš cez **Download JSON** export Atlas 1.0 so všetkými zariadeniami lokality aj pri starších behoch. Vytvára sa pri stiahnutí z interného reportu. **Download text report** ponecháva textový súhrn behu. Pre Cisco SMB používame označenia zo vzorky `SW`, `cisco_smb` a `s350`. Ak interný report neumožňuje určiť typ zariadenia, export uvádza `unknown`. Lokalita bez F5 exportu vráti pre tento parameter 404. Na kontrolu fázy C použi nasledujúce príkazy.

```bash
jq -e '.schema_version == "1.0" and (.devices|length > 0) and all(.devices[];
  .collection_stats.status == "completed" and .collection_stats.successful == 11 and
  (.collection_output|length == 11) and
  all(.collection_output[]; .status == "success" and .truncated == false and
    .error == null and (.raw_cli|length > 0)) and
  .collection_output[-1].command == "cd /; list sys file ssl-cert recursive")' "$out/f5.json"
jq '.devices[] | {hostname, bytes:(.collection_output[-1].raw_cli | utf8bytelength)}' "$out/f5.json"
jq -r '.devices[] | .hostname, .collection_output[-1].raw_cli' "$out/f5.json" | less
```

Porovnaj celý zoznam a posledný objekt s manuálnym výstupom rovnakého používateľa a rovnakého člena HA. Over prístup do očakávaných partícií a neprítomnosť stránkovania. V SSH audite skontroluj jedno overenie a sekvenčné kanály. Pri odmietnutí ďalšieho kanála zaznamenaj obmedzenie a zastav ďalšie rozširovanie.

## Obmedzenia a predpoklady

- Bez živého testu nemožno overiť správanie TMOS pri chybách, reuse ani úplnosť certifikátov. Korektný EOF a rc 0 nedokazujú, že zariadenie vrátilo všetky objekty. Detekcia hlášok je heuristická. Aj varovanie na stderr môže spôsobiť chybu.
- Vzorka JSON neurčuje všetky chybové stavy. Používame `completed`, `partial`, `failed`, bezpečný kód v `error` a null čas pri nevykonanom príkaze. `device_type` je pre tento POC `load-balancer`, model je z NetBoxu. Citlivé reťazce sa redigujú, okrajové medzery a konce riadkov sa normalizujú.
- Predvolený limit je 1 048 576 bajtov na príkaz. Pri prekročení, stránkovaní alebo neúplnom EOF sa neúplný text zahodí a export má `truncated=true`. Pri timeoute sa text zahodí a stav je `timeout`. Limit na stiahnutie súboru je 64 MiB. Dve uložené reprezentácie zväčšujú spotrebu disku.
- Predvolené timeouty SSH sú 10 s na spojenie a 120 s na príkaz. Runner pre raw používa najmenej 900 s na úlohu, štandardný VPN klient predvolene čaká 330 s. Dlhý beh môže skončiť skôr na VPN klientovi. Dynamický Check Point SNX kolektor číta iba [overené SSH kľúče daného tenanta](../checkpoint-snx.md#f5-collector-host-keys). Bez kľúčov F5 spojenie odmietne. Pri zlyhaní VPN pred začatím zberu môže vzniknúť len chyba behu bez F5 súboru.
- Nevykonalo sa nasadenie, zákaznícky test, zmena BIG-IP, migrácia iných výrobcov ani rozšírenie diagnostického balíka.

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
