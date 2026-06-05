#!/usr/bin/with-contenv bashio

bashio::log.info "Starting Quido MQTT Bridge..."

export MQTT_BROKER=$(bashio::config 'mqtt_broker')
export MQTT_PORT=$(bashio::config 'mqtt_port')
export MQTT_USER=$(bashio::config 'mqtt_user')
export MQTT_PASSWORD=$(bashio::config 'mqtt_password')
export MQTT_DISCOVERY=$(bashio::config 'mqtt_discovery')
export SNMP_WRITE_COMMUNITY=$(bashio::config 'snmp_write_community')
export SNMP_OID_BASE=$(bashio::config 'snmp_oid_base')
export FLASK_PORT=5000

device_count=$(bashio::config 'devices | length')
bashio::log.info "Configuring ${device_count} device(s)..."

i=0
while [ "${i}" -lt "${device_count}" ]; do
    name=$(bashio::config "devices[${i}].name" \
        | tr '[:lower:]' '[:upper:]' \
        | tr -- '-.' '_')
    url=$(bashio::config "devices[${i}].url")

    export "QUIDO_${name}_URL=${url}"
    bashio::log.info "Device: ${name} -> ${url}"

    if bashio::config.has_value "devices[${i}].snmp_community"; then
        export "QUIDO_${name}_SNMP_COMMUNITY=$(bashio::config "devices[${i}].snmp_community")"
    fi

    if bashio::config.has_value "devices[${i}].snmp_oid_base"; then
        export "QUIDO_${name}_SNMP_OID_BASE=$(bashio::config "devices[${i}].snmp_oid_base")"
    fi

    if bashio::config.has_value "devices[${i}].user"; then
        export "QUIDO_${name}_USER=$(bashio::config "devices[${i}].user")"
    fi

    if bashio::config.has_value "devices[${i}].password"; then
        export "QUIDO_${name}_PASSWORD=$(bashio::config "devices[${i}].password")"
    fi

    i=$((i + 1))
done

bashio::log.info "MQTT broker: ${MQTT_BROKER}:${MQTT_PORT}"
bashio::log.info "Listening on port ${FLASK_PORT}"

exec gunicorn \
    --bind "0.0.0.0:${FLASK_PORT}" \
    --access-logfile - \
    --error-logfile - \
    --enable-stdio-inheritance \
    quido-mqtt:app
