# Migrazione della protezione storage — procedura per il supporto

## 1. Scopo e risultato atteso

Questa procedura riguarda server RHEL 10 con Docker e systemd. Migra **recording e
snapshot**, comprese le istanze aggiuntive, alla verifica del filesystem prima
dell'avvio. Non sposta e non cancella registrazioni, snapshot o database.

Dopo la migrazione:

- Ogni istanza usa il filesystem registrato tramite UUID.
- Un disco assente o diverso blocca soltanto i servizi che lo utilizzano.
- Reboot, restart e recovery usano Compose e immagini installati localmente.
- I download avvengono soltanto durante installazione/aggiornamento espliciti.
- `agent-k` delega i restart dei servizi protetti al controllo host.

**Stato del rilascio:** eseguire prima su una macchina di test. I test di logica,
rendering Compose e bind Linux non sostituiscono il collaudo completo di reboot,
systemd e Docker su RHEL 10. Non considerare conclusa la qualificazione del
rilascio finché quel collaudo non è stato completato.

## 2. Prima di iniziare

Concordare una finestra di manutenzione: l'aggiornamento può interrompere
registrazione e generazione snapshot e ricreare altri servizi della suite.

Verificare con chi prepara il rilascio:

1. Il branch `hypernode_deploy` contiene i nuovi updater, i Compose e
   `installer_docker_for_RHEL/storage_guard/{bootstrap.sh,guard.py}`.
2. È stata pubblicata l'immagine **agent-k modificata**, con label
   `com.arteco.storage-guard-client=1`.
3. Sono noti il `DEPLOY_BRANCH`, il tag applicativo previsto negli env e
   l'eventuale `AGENT_K_TAG` alternativo.

**Il branch di deployment non seleziona automaticamente una nuova immagine
agent-k o un nuovo tag applicativo.** Non cambiare `DOCKER_TAG` se non previsto
dall'aggiornamento concordato.

Controllare i prerequisiti:

```bash
python3 --version
docker compose version
systemctl is-active docker
command -v findmnt blkid findfs mount systemd-escape
```

Serve Compose v2 con profili, configurazione JSON e `create_host_path: false`.
La verifica locale è stata effettuata con Compose v2.39.4; usare la versione
qualificata per il prodotto. Eseguire gli updater con `sudo`.

### Selezionare l'immagine agent-k dall'installer

Nell'ambiente dell'installer (oppure nel suo `.env`), per questo rilascio impostare:

```dotenv
DEPLOY_BRANCH=AST-7315
AGENT_K_TAG=AST-7315
```

L’immagine è sempre `artecoglobalcompany/agent-k:<AGENT_K_TAG>`.
Serve la versione dell'installer che propaga `AGENT_K_TAG`. Riavviare l'app dopo
aver modificato il suo ambiente. Il valore viene passato anche attraverso SSH/sudo
e salvato in `.hypernode-install-env.log` (o nel file della singola istanza) e nella
replica di sistema. Un valore esplicito nell'installer prevale sul valore salvato;
se manca, gli updater mantengono quello dell'env. Solo in assenza di entrambi si
usa `artecoglobalcompany/agent-k:latest`. Il tag applicativo `DOCKER_TAG` non cambia.
Pubblicare soltanto un branch nel repository agent-k non crea l'immagine: occorre
anche buildarla e pubblicarla nel registry.

## 3. Identificare le istanze, gli env e i percorsi reali

Elencare anche i container fermi:

```bash
sudo docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'
sudo ls -la /etc/.hypernode/
```

Individuare il file effettivamente utilizzato:

| Installazione | File env |
|---|---|
| Suite | `.hypernode-install-env.log` |
| Istanza aggiuntiva | `.hypernode-install-<PROCESS_NAME>-env.log` |

Di norma ne esiste una copia in `/etc/.hypernode/` e una nella directory di
installazione. Se sono diverse, stabilire quale descrive l'installazione attuale;
passarla esplicitamente con `--env-file`. Non modificare una copia e poi usare
inconsapevolmente l'altra.

Leggere solo i campi necessari, senza pubblicare l'intero file che contiene anche
credenziali. Sostituire il percorso dell'esempio se necessario:

```bash
sudo grep -E '^(export )?(MACHINE|PROCESS_NAME|RECORDING_PATH|SNAPSHOT_PATH|RECORDING_FILESYSTEM_UUID|SNAPSHOT_FILESYSTEM_UUID|DOCKER_TAG)=' \
  /etc/.hypernode/.hypernode-install-env.log
```

Per le istanze aggiuntive annotare il **nome completo del container**, ad esempio
`recording_additional-...`: i comandi operativi non usano sempre il nome generico.

## 4. Salvare la configurazione prima della migrazione

Creare una copia protetta della configurazione e dell'inventario. Questo è un
backup della configurazione, **non** dei database o dei dati registrati.

```bash
BACKUP_DIR="/var/backups/hypernode-storage-$(date +%Y%m%d-%H%M%S)"
sudo install -d -m 700 "$BACKUP_DIR"
sudo cp -a /etc/fstab "$BACKUP_DIR/fstab"
sudo cp -a /etc/.hypernode "$BACKUP_DIR/hypernode-config"
sudo docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}' \
  | sudo tee "$BACKUP_DIR/containers.txt" >/dev/null
```

Copiare nella stessa directory anche il file env scelto se è esterno a
`/etc/.hypernode/`. Annotare il percorso del backup nel ticket, senza allegare
credenziali in chiaro.

## 5. Identificare il filesystem previsto

```bash
lsblk -o NAME,SIZE,FSTYPE,UUID,MOUNTPOINTS
findmnt --fstab -o TARGET,SOURCE,FSTYPE,OPTIONS
findmnt -T /recording -o TARGET,SOURCE,FSTYPE,UUID
findmnt -T /snapshot -o TARGET,SOURCE,FSTYPE,UUID
```

Negli ultimi due comandi usare i path effettivi degli env se diversi.
**`df -h` da solo non basta:** può non mostrare separatamente i bind mount.

Distinguere sempre:

- **Previsto:** filesystem identificato dalla configurazione persistente.
- **Effettivo:** filesystem attualmente visibile al path.

Se il disco manca, il secondo potrebbe essere la root. **Non copiare il suo UUID
come soluzione al blocco.**

### Caso A — Disco aggiuntivo montato direttamente

Esempio: `fstab` associa un UUID a `/data1`, mentre `RECORDING_PATH` è
`/data1/recording`.

**Azione:** nessun UUID manuale. La migrazione usa l'UUID configurato, anche se il
disco è temporaneamente assente. L'avvio attende il filesystem corretto.

### Caso B — Disco aggiuntivo esposto tramite bind

Esempio della macchina di test:

```fstab
UUID=09eea9ba-bf91-4774-a496-cae63639c992 /mnt/hypernode-data ext4 defaults,nofail 0 2
/mnt/hypernode-data/recording /recording none bind 0 0
/mnt/hypernode-data/snapshot /snapshot none bind 0 0
```

**Azione:** nessun UUID manuale. La migrazione segue i bind fino al mount del disco.
Entrambi i servizi devono vedere UUID `09eea9ba-bf91-4774-a496-cae63639c992`.

Non copiare queste righe su altre macchine: descrivono questo caso specifico.
Non rimuovere `nofail` e non creare dipendenze globali di Docker dai dischi.

### Caso C — Storage intenzionale sul disco di sistema

L'identificazione è automatica se:

- Il path è `/recording` oppure `/snapshot`, secondo il layout dell'installer.
- `.hypebundle` contiene un GUID valido, il servizio/istanza corretto e lo stesso
  `MACHINE` dell'env.
- `fstab` identifica la root e il filesystem effettivo coincide con quella root.
- Non esiste un mount configurato più specifico: in quel caso prevale quest'ultimo.

Controllare, nei path effettivi:

```bash
sudo cat /recording/.hypebundle
sudo cat /snapshot/.hypebundle
```

**Azione:** nessun UUID manuale quando tutti i requisiti coincidono.

Il marker è scritto dall'applicazione a ogni avvio, non dall'installer. Da solo
non prova che il filesystem sia corretto. Non crearlo o modificarlo per aggirare
un blocco e non interpretare `serviceGuid` o `machine` come UUID del filesystem.

### Caso D — Configurazione non ricostruibile automaticamente

Esempi: path personalizzato sulla root, marker mancante/non coerente, mount
manuale senza configurazione persistente riconoscibile.

**Azione:** accertare prima il disco previsto con l'inventario dell'installazione,
`lsblk` e la configurazione dei mount. Poi seguire il paragrafo 8. Se non è possibile
stabilire quale disco sia quello corretto, mantenere il servizio fermo e coinvolgere
chi conosce l'installazione. Non scegliere il disco con più spazio libero.

## 6. Eseguire l'aggiornamento esplicito

Usare l'installer locale selezionando il branch concordato oppure i comandi sotto.
Eseguirli dalla directory `hypernode_deploy` del server. Sull'host gli script
si trovano direttamente in questa directory, per esempio `./native_update.sh`
e `./native_service_update.sh`: non è prevista una sottocartella
`installer_docker`. Quest'ultima compare negli URL perché appartiene al layout
del repository, non al percorso locale sull'host.

Il valore seguente è un segnaposto da sostituire:

```bash
DEPLOY_BRANCH='nome-del-branch-di-test'
```

Assicurarsi di eseguire **il nuovo script**, non soltanto di passare il branch a
una vecchia copia. Per scaricare la copia della suite nel checkout locale:

```bash
curl --fail --location --connect-timeout 5 --max-time 30 \
  "https://raw.githubusercontent.com/Arteco-Global/hypernode_deploy/refs/heads/${DEPLOY_BRANCH}/installer_docker_for_RHEL/native_update.sh" \
  -o ./native_update.sh.download
bash -n ./native_update.sh.download
```

Procedere solo se entrambi i comandi terminano senza errore. Conservare una copia
dello script precedente, quindi sostituirlo:

```bash
cp -p ./native_update.sh ./native_update.sh.before-storage
mv ./native_update.sh.download ./native_update.sh
chmod +x ./native_update.sh
```

Per un servizio aggiuntivo eseguire la stessa preparazione sostituendo
`native_update.sh` con `native_service_update.sh` sia nell’URL sia nei nomi dei
file locali. Nell’URL mantenere il prefisso `installer_docker_for_RHEL/`.

### Suite

```bash
sudo env DEPLOY_BRANCH="$DEPLOY_BRANCH" \
  bash ./native_update.sh \
  --deploy-branch "$DEPLOY_BRANCH" \
  --env-file /etc/.hypernode/.hypernode-install-env.log
```

### Singolo servizio aggiuntivo

Sostituire il nome del file con quello reale:

```bash
sudo env DEPLOY_BRANCH="$DEPLOY_BRANCH" \
  bash ./native_service_update.sh \
  --deploy-branch "$DEPLOY_BRANCH" \
  --env-file '/etc/.hypernode/.hypernode-install-<PROCESS_NAME>-env.log'
```

Il segnaposto `<PROCESS_NAME>` non va incollato letteralmente nella shell.
Se l'env non identifica il servizio, aggiungere `--service recording` oppure
`--service snapshot` al comando dell'updater dei servizi aggiuntivi.

Se il rilascio usa un'immagine agent-k specifica, aggiungere al comando `sudo env`
anche `AGENT_K_TAG='tag-concordato'`. Non usare un tag improvvisato.

Conservare il log dell'update in un luogo protetto: può contenere parametri
installativi. Un messaggio di fallback alla cache significa che non è stata
acquisita la risorsa remota; non certifica che sia stata installata la nuova release.

## 7. Verifiche dopo l'aggiornamento

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py list
sudo python3 /etc/.hypernode/storage-guard/guard.py check
sudo systemctl status hypernode-storage-api.service --no-pager
sudo systemctl list-units 'hypernode-storage@*' --all --no-pager
sudo docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}'
sudo docker inspect -f '{{.Name}} restart={{.HostConfig.RestartPolicy.Name}}' recording snapshot
```

Per le istanze aggiuntive sostituire i nomi nell'ultimo comando. Le restart policy
dei servizi protetti devono essere `no`; il riavvio è gestito dall'host.

Il comando `check` deve terminare con codice zero per le istanze attese attive.
Una unit systemd `active` può essere ancora in attesa del disco: da sola non prova
che il container stia registrando.

Verificare anche dal client che nuove registrazioni e nuovi snapshot siano
prodotti e leggibili. Controllare che i dati precedenti rimangano disponibili.
Il bind Docker ora usa un path tecnico sotto `/run/hypernode-storage`: è previsto.
Negli env `RECORDING_PATH` e `SNAPSHOT_PATH` devono restare i path originali.

### Reboot di collaudo

Nella finestra di test, dopo il buon esito dei controlli, eseguire il reboot
concordato. Ripetere tutti i controlli sopra e verificare la produzione di nuovi
dati. Il boot non deve scaricare Compose, script o immagini.

Per qualificare il rilascio, ripetere su una macchina di laboratorio con disco
ritardato o assente. Non scollegare né smontare dischi di produzione per simulare
un guasto. Con più dischi, verificare che i servizi su quelli validi restino attivi.

## 8. Inserire un UUID manuale, solo quando necessario

### 8.1 Ricavare l'identità giusta

```bash
lsblk -o NAME,SIZE,FSTYPE,UUID,MOUNTPOINTS
findmnt --fstab -o TARGET,SOURCE,FSTYPE,OPTIONS
```

Individuare la **partizione/filesystem destinata ai dati**, confrontando dimensione,
mount e inventario della macchina. Se già montata correttamente, verificare con
`findmnt -T <path> -o TARGET,SOURCE,FSTYPE,UUID`, sostituendo `<path>`.

Usare la colonna **UUID**, non PARTUUID, nome device, `serviceGuid` o `machine`.
Se il disco non è collegato e l'UUID non risulta nella configurazione o nella
documentazione, ripristinare il disco o recuperare l'inventario: non inventarlo.

### 8.2 Modificare l'env effettivamente usato

Per la suite:

```bash
sudoedit /etc/.hypernode/.hypernode-install-env.log
```

Per un servizio aggiuntivo aprire il relativo `.hypernode-install-…-env.log`.
Aggiungere solo le righe necessarie, sostituendo i valori d'esempio:

```bash
RECORDING_FILESYSTEM_UUID='UUID-del-filesystem-destinato-a-recording'
SNAPSHOT_FILESYSTEM_UUID='UUID-del-filesystem-destinato-a-snapshot'
```

I due UUID possono coincidere oppure essere diversi. Lasciare invariati path,
quote, credenziali e `MACHINE`. Non aggiungere la riga di un servizio non coinvolto.
Rieseguire il comando del paragrafo 6 con `--env-file` riferito al file modificato.

**Attenzione:** l'UUID esplicito prevale sull'inferenza da `fstab`. Deve descrivere
il disco realmente previsto, non servire a far passare il controllo sul disco sbagliato.

Se un UUID è già registrato per lo stesso path, l'update lo conserva: cambiare
soltanto l'env non sostituisce un'identità già acquisita. Vedere il caso 9.9.

## 9. Cosa fare se…

### 9.1 Il disco è assente o compare un timeout

1. Confrontare UUID atteso nei log, `lsblk`, `fstab` e `findmnt -T`.
2. Ripristinare collegamento/disponibilità del disco e i mount previsti.
3. Non creare directory sostitutive sulla root e non cambiare l'UUID atteso.
4. Ripetere `guard.py check` e verificare il recupero.

Il controllo ritenta ogni 5 secondi per 120 secondi. Dopo il fallimento il
supervisore riprova dopo 60 secondi. L'updater può terminare con errore dopo la sua
attesa di 180 secondi, mentre il recovery indipendente continua.

Per anticipare un tentativo dopo il ripristino:

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording restart
```

Usare il nome esatto dell'istanza. Se era stata disabilitata intenzionalmente,
usare `enable` invece di `restart`.

### 9.2 Il disco è montato, ma `/recording` o `/snapshot` vede ancora la root

Il bind potrebbe essere stato acquisito prima del disco. Montare il disco non
corregge automaticamente un bind già sbagliato.

Nella finestra di manutenzione:

1. Disabilitare le istanze coinvolte con i comandi del caso 9.7.
2. Verificare che siano ferme e che il mount del disco abbia l'UUID atteso.
3. Ripristinare i bind originali usando le voci di `fstab`, in ordine: disco,
   poi bind. Se un bind errato è già montato, occorre smontarlo prima di rimontarlo.
4. Se lo smontaggio segnala risorsa occupata, individuare l'utilizzatore; non
   usare `umount -f` o `umount -l` per forzare la procedura.
5. Verificare nuovamente ciascun path con `findmnt -T`, quindi riabilitare le istanze.

Per il caso specifico `/mnt/hypernode-data`, una volta risolta l'eventuale presenza
di bind errati, i comandi di mount da fstab sono `sudo mount /mnt/hypernode-data`,
`sudo mount /recording` e `sudo mount /snapshot`. Non eseguirli alla cieca su mount
già attivi o su macchine con un layout diverso.

### 9.3 Compare `configuration-required` o non si riesce a ricavare l'UUID

Controllare i casi A–D del paragrafo 5. Per un bind configurato in `fstab`, assicurarsi
di avere pubblicato anche la versione del guard che segue i bind.

Se i dati sono intenzionalmente sulla root, controllare marker, nome istanza,
`MACHINE` e path. Non modificare `MACHINE` o `.hypebundle` per farli coincidere.
Se l'intenzione è accertata ma manca l'evidenza per il riconoscimento automatico,
usare l'UUID esplicito secondo il paragrafo 8.

### 9.4 Compare un filesystem diverso da quello atteso

Mantenere ferma l'istanza. Verificare se il disco è stato sostituito, se il bind è
errato o se il mount manca. Non aggiornare automaticamente l'UUID con quello
rilevato. Una sostituzione intenzionale segue il caso 9.9.

### 9.5 L'update rifiuta l'immagine agent-k

L'immagine deve avere la label di compatibilità prevista. Per la versione in uso:

```bash
sudo docker inspect -f '{{.Config.Image}}' agent-k
```

Con il riferimento immagine così ottenuto, oppure quello concordato per il rilascio:

```bash
sudo docker image inspect -f '{{index .Config.Labels "com.arteco.storage-guard-client"}}' repository:tag
```

Sostituire `repository:tag`. Il valore richiesto è `1`. Far pubblicare/pullare
l'immagine corretta tramite l'update esplicito e ripetere la procedura. Non aggiungere
manualmente una label a un'immagine vecchia e non riavviare il vecchio watchdog:
non contiene il nuovo comportamento. La migrazione può averlo lasciato fermo
appositamente; verificare separatamente lo stato dei servizi dati.

### 9.6 Internet non è disponibile o il download fallisce

Una cache valida può consentire di riutilizzare i componenti già acquisiti, ma
non aggiorna alla release nuova. Una prima migrazione priva di helper, Compose
o immagine agent-k compatibile in cache richiede il ripristino della connettività.
Un Compose scaricato ma invalido deve essere corretto dal team di rilascio;
non viene accettato come semplice indisponibilità di rete.

Reboot e recovery dopo una migrazione completata non richiedono Internet.

### 9.7 Devo fermare intenzionalmente un servizio e lasciarlo fermo

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording disable
sudo python3 /etc/.hypernode/storage-guard/guard.py control snapshot disable
```

Per riabilitare soltanto quelli desiderati:

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording enable
sudo python3 /etc/.hypernode/storage-guard/guard.py control snapshot enable
```

Sostituire i nomi per le istanze aggiuntive. Un semplice `docker stop` non è uno
stop persistente: il supervisore può interpretarlo come un crash e riavviare.

### 9.8 L'update è stato interrotto / compare `Instance is being updated`

Conservare log ed env; risolvere la causa dell'interruzione e rieseguire lo stesso
updater con branch ed env corretti. La migrazione è riprendibile e può aver lasciato
l'istanza sospesa per impedirne un avvio parziale.

Non cancellare il registro e non ripristinare `unless-stopped` per sbloccarla.
Non eseguire due update contemporaneamente.

### 9.9 Il disco è stato sostituito intenzionalmente, o l'UUID registrato è errato

È una nuova associazione del servizio al filesystem, non un normale retry.
Prima di procedere, accertare il nuovo disco, concordare la gestione dei dati
precedenti e aggiornare i mount persistenti. La procedura non trasferisce dati.

1. Salvare configurazione e registro come al paragrafo 4.
2. Disabilitare la sola istanza interessata.
3. Correggere nell'env il path e/o l'UUID esplicito, se necessario, e verificare i mount.
4. Rimuovere la registrazione della sola istanza con il comando host sotto.
5. Rieseguire l'updater appropriato con l'env corretto e verificare l'intera istanza.

Esempio per `recording`, da usare soltanto dopo i controlli precedenti:

```bash
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording disable
sudo python3 /etc/.hypernode/storage-guard/guard.py remove recording
```

`guard.py remove` disabilita la unit, rimuove il container e i bind tecnici gestiti,
quindi rimuove la registrazione. **Non cancella i file nel path recording.** Non è
la procedura generica `delete_service.sh`, che ha altre opzioni di pulizia.
Al successivo enrollment l'istanza torna abilitata. Un update della suite può
interrompere anche gli altri servizi: prevederlo nella finestra di manutenzione.

Non applicare questa procedura per aggirare un disco temporaneamente assente.

### 9.10 Il controllo host / socket non risponde

```bash
sudo systemctl status hypernode-storage-api.service --no-pager
sudo journalctl -u hypernode-storage-api.service -n 100 --no-pager
```

Se helper e unit sono presenti e coerenti, tentare il riavvio del solo servizio API:

```bash
sudo systemctl restart hypernode-storage-api.service
```

Se mancano file o il servizio continua a fallire, ripetere l'update corretto o
coinvolgere il team tecnico. `agent-k` non deve ripiegare su restart Docker diretti.

### 9.11 Dopo il reboot un servizio non parte

Controllare nell'ordine: Docker, mount effettivi, stato intenzionale dell'istanza,
log della unit, dipendenze applicative, disponibilità dell'immagine locale.

```bash
sudo journalctl -b -u 'hypernode-storage@*' -u hypernode-storage-api.service --no-pager
sudo python3 /etc/.hypernode/storage-guard/guard.py check
```

Il boot non scarica immagini mancanti. Ripristinarle tramite la procedura di update
esplicita. Non usare pulizie indiscriminate delle immagini durante la migrazione.

### 9.12 Trovo vecchi dati scritti sul filesystem sbagliato

Non eliminarli e non spostarli automaticamente. La migrazione impedisce nuovi avvii
errati ma non bonifica le registrazioni precedenti. Raccogliere le evidenze e
seguire il [playbook disco pieno](ROOT_FULL_RECORDING_SNAPSHOT_PLAYBOOK.md), tenendo
conto che i restart dei servizi migrati devono passare dal guard, non da Docker.

## 10. Criteri di chiusura del ticket

- Branch, tag applicativi e immagine agent-k effettivamente installati annotati.
- File env utilizzato e backup identificati.
- UUID previsto ed effettivo coincidono per ogni istanza interessata.
- `guard.py check` completato con successo per i servizi attesi attivi.
- Servizi intenzionalmente disabilitati documentati separatamente.
- Nuove registrazioni/snapshot prodotti e consultabili; dati precedenti presenti.
- Reboot di collaudo completato, se previsto dal ticket.
- Nessun ripristino delle vecchie restart policy o bypass del controllo host.

In caso di errore raccogliere nome istanza, path originale, UUID atteso/effettivo,
output di `findmnt`/`lsblk`, esito updater e log delle unit. Oscurare credenziali e
altre informazioni riservate prima di allegare materiale al ticket.

## 11. Recupero e rollback

Preferire il recupero con la stessa release: correggere mount o configurazione e
rieseguire l'updater. Un rollback agli script precedenti potrebbe ripristinare
avvii senza protezione. Non ripristinare alla cieca l'intero backup o le restart
policy automatiche: per un rollback di prodotto coinvolgere il team di rilascio,
mantenendo ferme le istanze di cui non è garantita la destinazione dei dati.

Riferimento tecnico: [STORAGE_PROTECTION.md](STORAGE_PROTECTION.md).
