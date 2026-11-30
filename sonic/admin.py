import argparse
import json

from .contracts import Profile
from .db import Base, Session, create_user, engine
from .voice import LANGUAGES


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init-db")
    add = actions.add_parser("create-user")
    add.add_argument("role", choices=("worker", "contractor", "engineer"))
    add.add_argument("name")
    add.add_argument("--language", choices=LANGUAGES, default="en-IN")
    args = parser.parse_args()
    if args.action == "init-db":
        Base.metadata.create_all(engine)
        return
    profile = Profile(name=args.name, language=args.language)
    with Session.begin() as db:
        user, token = create_user(db, profile.name, args.role, profile.language)
    print(json.dumps({"id": user.id, "token": token}))


if __name__ == "__main__":
    main()
