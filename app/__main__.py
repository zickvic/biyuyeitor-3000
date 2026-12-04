from app.config import get_settings


def main():
    settings = get_settings()
    print("Personal Finance Manager | Foundation OK")
    print(f"Environment: {settings.environment}")
    print(f"Timezone: {settings.timezone.key}")
    print(f"Currency: {settings.currency}")

if __name__ == "__main__":
    main()
