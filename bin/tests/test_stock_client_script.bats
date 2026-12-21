#!/usr/bin/env bats
# bin/install_stock_pifinder_client.sh: the options and what a dry run says. Nothing is installed or changed.

setup() {
    SCRIPT="${BATS_TEST_DIRNAME}/../install_stock_pifinder_client.sh"
}

@test "dry run: builds the driver only, writes nothing, names no PiFinder folder" {
    run bash "${SCRIPT}" install --dry-run --skip-packages --prefix "${BATS_TMPDIR}/stockclient-dry"
    [ "$status" -eq 0 ]
    [[ "$output" == *"cmake -S"* ]]
    [[ "$output" == *"pfsm-stock-client.service"* ]]
    [[ "$output" != *"~/PiFinder"* ]]
    [ ! -e "${BATS_TMPDIR}/stockclient-dry" ]
}

@test "dry run with --no-service: no service is written" {
    run bash "${SCRIPT}" install --dry-run --skip-packages --no-service --prefix "${BATS_TMPDIR}/stockclient-dry"
    [ "$status" -eq 0 ]
    [[ "$output" == *"service not installed"* ]]
    [[ "$output" != *"write /etc/systemd"* ]]
}

@test "dry run: the position server port is the one asked for" {
    HOME="${BATS_TMPDIR}" run bash "${SCRIPT}" install --dry-run --skip-packages --no-service --pos-port 4999 --prefix "${BATS_TMPDIR}/stockclient-dry"
    [[ "$output" == *"TCP 127.0.0.1:4999"* ]]
}

@test "an unknown option is refused" {
    run bash "${SCRIPT}" install --nonsense
    [ "$status" -eq 2 ]
}
