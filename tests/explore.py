"""Interactive local terminal demo. Run make explore or make kind-explore."""

from demo import GATEWAY, get, lookup, ready, request, validate, wait


def run():
    status = wait(ready, 60)
    if status["head"] != 0:
        raise SystemExit("Run make demo first to set head sampling to 0%.")
    print("\nHINDSIGHT   ·   gateway → orders → inventory   ·   head sampling 0%")
    print("Enter a number, then open the printed Jaeger URL. Type q to exit.")
    last = None
    while True:
        print("\n1  Record ordinary request      2  Recover last ordinary request")
        print("3  Inventory exception          4  Slow stock lookup")
        print("5  Parallel calls              6  Queue and three preceding requests")
        try:
            choice = input("\nSelect > ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if choice in {"q", "quit", "exit"}:
            return
        if choice == "1":
            last = request("normal")
            print(f"{last}   {'in Jaeger' if lookup(last) else 'local only'}")
            print("Choose 2 before the agents evict the trace.")
        elif choice == "2":
            if not last:
                print("Record an ordinary request with 1 first.")
                continue
            if not get(f"{GATEWAY}/collect/{last}", True)["published"]:
                print("The local agent could not accept this trigger.")
                continue
            try:
                validate(last, "manual")
            except TimeoutError:
                print("Incomplete or expired. Try again with 1.")
            last = None
        elif choice == "3":
            validate(request("error"), "exception")
        elif choice == "4":
            validate(request("slow"), "slow")
        elif choice == "5":
            validate(request("fanout"), "fanout", 9)
        elif choice == "6":
            lateral = [request("remember") for _ in range(3)]
            tid = request("queue")
            for other in lateral + [tid]:
                validate(other, "queue", primary=tid)


if __name__ == "__main__":
    run()
