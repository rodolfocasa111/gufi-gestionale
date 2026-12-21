// Indirizzo del server dell'app. Non è una chiave: può stare nel codice pubblico.
const SERVER = location.port === "8080" // prove in locale
  ? "http://localhost:8000"
  : "https://sgrawiiemiibcwgdehxe.supabase.co/functions/v1/app-operatori";
