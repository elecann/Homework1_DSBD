import requests
import json
import sys
import time
import uuid 
import re
from typing import Dict, Any, Optional

EMAIL_REGEX = r"^[\w\.-]+@[\w\.-]+\.\w+$"
# --- CONFIGURAZIONE DEGLI ENDPOINT ---
# N.B.: Le porte devono corrispondere a quelle esposte in docker-compose.yml
USER_MANAGER_URL = "http://localhost:8000"
DATA_COLLECTOR_URL = "http://localhost:8001"

def call_api(url: str, method: str, data: Optional[Dict[str, Any]] = None, expected_status: int = 200) -> Optional[Dict[str, Any]]:
    """
    Funzione helper per eseguire le chiamate REST e gestire gli errori.
    Traduce la risposta HTTP in un output leggibile per l'utente.
    """
    headers = {"Content-Type": "application/json"}
    
    try:
        if data:
            response = requests.request(method, url, headers=headers, json=data)
        else:
            response = requests.request(method, url)
        
        # Mostra l'endpoint chiamato per tracciare
        print(f"\n[RISPOSTA {method} {url.split('localhost:')[1]}]")
        print(f"  > Stato HTTP: {response.status_code}")
        
        # Verifica lo stato
        if response.status_code == expected_status:
            print(f"  > RISULTATO: SUCCESSO (Atteso {expected_status})")
        else:
            print(f"  > RISULTATO: FALLIMENTO (Atteso {expected_status}, Ricevuto {response.status_code})")
            
        # Stampa il corpo della risposta (utile per il debugging degli errori)
        if response.text:
            try:
                response_json = response.json()
                print("  > Body:", response_json)
                return response_json
            except json.JSONDecodeError:
                print("  > Body (Non JSON):", response.text)
                return None
                
    except requests.exceptions.ConnectionError:
        print(f"\n[ERRORE CONNES. FATALE] Impossibile connettersi a {url}. Docker non è in esecuzione.")
        print("Assicurati che 'docker compose up -d' sia stato eseguito.")
    except Exception as e:
        print(f"\n[ERRORE GENERICO]: {e}")
    return None

# --- AZIONI SU USER MANAGER (Porta 8000) ---

def register_user_action():
    print(""" REGISTRAZIONE NUOVO UTENTE """)
    # Chiedi all'utente se vuole testare AT-MOST-ONCE
    test_at_most_once = input("Vuoi testare AT-MOST-ONCE con un request_id fisso? (s/n): ").lower() == "s"

    while True:
        email = input("Inserisci Email: ")
        if not re.match(EMAIL_REGEX, email):
            print("Email non valida")
            continue
        break

    name = input("Inserisci Nome: ")

    # Genera request_id
    if test_at_most_once:
        request_id = "test-1234-abcd-5678"  # request_id fisso per test
    else:
        
     request_id = str(uuid.uuid4())
    user_data = {"email": email, "name": name, "request_id" : request_id}
    print("\nTentativo di Registrazione...")
    call_api(f"{USER_MANAGER_URL}/users/register", "POST", user_data, 201)


def delete_user_action():
    print("\n--- CANCELLAZIONE UTENTE ---")
    email = input("Inserisci Email da cancellare: ")
    print("\nTentativo di Cancellazione...")
    call_api(f"{USER_MANAGER_URL}/users/{email}", "DELETE", expected_status=200)
    call_api(f"{DATA_COLLECTOR_URL}/interests/{email}", "DELETE", expected_status=200)
# --- AZIONI SU DATA COLLECTOR (Porta 8001) ---

def add_interest_action():
    print(""" AGGIUNGI INTERESSE VOLI """)
    email = input("Email utente: ")
    airport_icao = input("Codice ICAO Aeroporto: ")
    interest_data = {"email": email, "airport_icao": airport_icao}
    print("\nTentativo di Aggiunta Interesse...")
    call_api(f"{DATA_COLLECTOR_URL}/interests", "POST", interest_data, 201)
    
def query_latest_flight_action():
    print("""Cerca Ultimo volo in partenza: """)
    airport_icao = input("Codice ICAO Aeroporto: ")
    print("\nTentativo di Query (Ultima Partenza/Arrivo)...")
    call_api(f"{DATA_COLLECTOR_URL}/flights/latest/{airport_icao}", "GET", expected_status=200)

def query_average_flights_action():
    print("""Cerca la media degli ultimi x giorni: """)
    airport_icao = input("Codice ICAO Aeroporto: ")
    days = input("Numero di giorni per la media (Default: 7): ") or 7
    try:
        days = int(days)
    except ValueError:
        print("Errore: Il numero di giorni deve essere un numero intero.")
        return
    print("\nTentativo di Query (Media)...")
    call_api(f"{DATA_COLLECTOR_URL}/flights/average/{airport_icao}?days={days}", "GET", expected_status=200)

# --- MENU PRINCIPALE ---

def print_menu():
    print("MAIN MENU:")
    print("1. Registra Nuovo Utente")
    print("2. Cancella Utente")

    print("USER MENU")
    print("3. Aggiungi Interesse Voli")
    print("4. Cerca ultimo volo in partenza")
    print("5. Cerca la media degli ultimi x giorni sul numero di voli in partenza")
    print("0. Esci")


def main_menu():
    while True:
        print_menu()
        choice = input("Scegli un'azione [0-5]: ")
        
        if choice == '1':
            register_user_action()
        elif choice == '2':
            delete_user_action()
        elif choice == '3':
            add_interest_action()
        elif choice == '4':
            query_latest_flight_action()
        elif choice == '5':
            query_average_flights_action()
        elif choice == '0':
            print("Uscita dal client di test. Arrivederci!")
            break
        else:
            print("Scelta non valida. Riprova.")
        
        time.sleep(2) # Pausa per leggere l'output

if __name__ == "__main__":
    main_menu()
