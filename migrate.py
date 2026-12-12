import argparse

from database import init_database


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    init_database()
    print("database migration check passed" if args.check else "database initialized")


if __name__ == "__main__":
    main()
