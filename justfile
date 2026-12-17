# Task runner for seapodym-twin-docker-image. Run `just` to list recipes.

# Show available recipes
default:
    @just --list

# Sync the environment (all dependency groups and extras)
sync:
    uv sync --all-extras

# Lint with ruff
lint:
    uv run ruff check .

# Format with ruff
format:
    uv run ruff format .

# Type-check with pyright
typecheck:
    uv run pyright

# Run the test suite
test:
    uv run pytest

# Run lint, type-check and tests
check: lint typecheck test

# Install the pre-commit hooks
hooks:
    uv run pre-commit install

# Compile SEAPODYM from a local clone into dist/ (once per SEAPODYM version; then pin its sha256 in the Dockerfile)
seapodym-dist clone:
    docker build --build-context seapodym-git={{clone}}/.git --target dist --output type=local,dest=dist .
    sha256sum dist/*.tar.gz

# Build the test image from dist/ and run the habitat check
image-test:
    docker build --build-context seapodym-dist=dist --target test -t seapodym-twin-process:test .
    docker run --rm seapodym-twin-process:test check-habitat

# Build the release image from dist/
image:
    docker build --build-context seapodym-dist=dist -t seapodym-twin-process:dev .
