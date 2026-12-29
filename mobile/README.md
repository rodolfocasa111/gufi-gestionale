# App nativa Android e iPhone

Contiene i file di `../app` e aggiunge posizione a schermo spento, notifiche per le verifiche e rilevamento delle posizioni falsificate.
Identificativo: `it.gufidellanotte.operatori`. Serve Node 24.

```sh
npm ci
npm run sync        # da rifare dopo ogni modifica in ../app
```

## Android
Servono Android SDK 37 e Java 21. La firma sta in `android/keystore.properties` con il relativo file `.jks`: **mai nel repository**. Senza la stessa chiave non si possono aggiornare le app già installate.

```sh
cd android && ./gradlew assembleRelease bundleRelease
```
L'APK si installa direttamente, l'AAB si carica su Google Play. A ogni versione aumenta `versionCode` in `android/app/build.gradle`.

## iPhone
Serve un Mac con Xcode: apri `ios/App/App.xcodeproj`, scegli il team Apple in *Signing & Capabilities*, poi *Product > Archive*.
