import argparse

from .chat import run


def main() -> None:
    parser = argparse.ArgumentParser(description="Chat with MayaKeeps in the terminal.")
    parser.add_argument(
        "--resume",
        type=int,
        metavar="SESSION_ID",
        help="continue a saved conversation using its session ID",
    )
    args = parser.parse_args()
    run(resume_session_id=args.resume)


if __name__ == "__main__":
    main()
