import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the local-only assignment demo backend."
    )
    parser.add_argument("--reload", action="store_true", help="Reload when source files change.")
    args = parser.parse_args()
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=8000,
        proxy_headers=False,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
