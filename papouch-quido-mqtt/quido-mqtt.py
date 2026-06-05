from flask import Flask, request, jsonify
from flask_mqtt import Mqtt
import json
import logging
import os
import re
import subprocess
import requests
import xml.etree.ElementTree as ET
from requests.auth import HTTPBasicAuth
from urllib.parse import urlparse

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
)

app = Flask(__name__)
app.logger.setLevel(logging.INFO)

app.config['MQTT_BROKER_URL'] = os.environ.get('MQTT_BROKER', 'localhost')
app.config['MQTT_BROKER_PORT'] = int(os.environ.get('MQTT_PORT', 1883))
app.config['MQTT_USERNAME'] = os.environ.get('MQTT_USER', '')
app.config['MQTT_PASSWORD'] = os.environ.get('MQTT_PASSWORD', '')

DEFAULT_SNMP_COMMUNITY = os.environ.get('SNMP_WRITE_COMMUNITY', 'private')
DEFAULT_SNMP_OID_BASE  = os.environ.get('SNMP_OID_BASE', '1.3.6.1.4.1.18248.16.3.1.1.1')
MQTT_DISCOVERY         = os.environ.get('MQTT_DISCOVERY', 'true').lower() == 'true'

# devices[name] = {url, snmp_host, snmp_community, snmp_oid_base, user, password,
#                  output_count, input_count, display_name, model}
devices = {}

def load_devices():
    for key, value in os.environ.items():
        m = re.fullmatch(r'QUIDO_([A-Z0-9]+)_URL', key)
        if not m:
            continue
        prefix = m.group(1)
        name = prefix.lower()
        devices[name] = {
            'url':            value,
            'snmp_host':      urlparse(value).hostname or value,
            'snmp_community': os.environ.get(f'QUIDO_{prefix}_SNMP_COMMUNITY', DEFAULT_SNMP_COMMUNITY),
            'snmp_oid_base':  os.environ.get(f'QUIDO_{prefix}_SNMP_OID_BASE',  DEFAULT_SNMP_OID_BASE),
            'user':           os.environ.get(f'QUIDO_{prefix}_USER', ''),
            'password':       os.environ.get(f'QUIDO_{prefix}_PASSWORD', ''),
            'output_count':   0,
            'input_count':    0,
            'output_names':   [],
            'input_names':    [],
            'display_name':   '',
            'model':          '',
        }
        logging.info(f"Device registered: {name!r}  url={value}  snmp_host={devices[name]['snmp_host']}")

def fetch_device_settings(name):
    dev = devices[name]
    try:
        logging.info(f"[{name}] Fetching settings from {dev['url']}/settings.xml")
        auth = HTTPBasicAuth(dev['user'], dev['password']) if dev['user'] else None
        response = requests.get(f"{dev['url']}/settings.xml", auth=auth, timeout=5)
        response.raise_for_status()
        ns = {'q': 'http://www.papouch.com/xml/quido/set'}
        root = ET.fromstring(response.content)
        output_items = root.findall('q:set[@box="11"]/q:item', ns)
        input_items  = root.findall('q:set[@box="10"]/q:item', ns)
        dev['output_count'] = len(output_items)
        dev['input_count']  = len(input_items)
        dev['output_names'] = [item.get('name', '') for item in output_items]
        dev['input_names']  = [item.get('name', '') for item in input_items]
        box8 = root.find('q:set[@box="8"]', ns)
        if box8 is not None:
            dev['display_name'] = box8.get('name', '')
        box12 = root.find('q:set[@box="12"]', ns)
        if box12 is not None:
            dev['model'] = box12.get('info', '')
        logging.info(
            f"[{name}] Loaded: {dev['input_count']} inputs, {dev['output_count']} outputs, "
            f"display_name={dev['display_name']!r}, model={dev['model']!r}"
        )
    except Exception as e:
        logging.error(f"[{name}] Failed to load settings.xml: {e}")

load_devices()
for name in devices:
    fetch_device_settings(name)

logging.info(f"MQTT broker: {app.config['MQTT_BROKER_URL']}:{app.config['MQTT_BROKER_PORT']}")
logging.info(f"MQTT discovery: {'enabled' if MQTT_DISCOVERY else 'disabled'}")
mqtt = Mqtt(app)

def mqtt_publish(topic, payload, retain=False):
    logging.debug(f"MQTT publish  topic={topic!r}  payload={payload!r}{'  retain=True' if retain else ''}")
    mqtt.publish(topic, payload, retain=retain)

def mqtt_subscribe(topic):
    logging.info(f"MQTT subscribe  topic={topic!r}")
    mqtt.subscribe(topic)

def publish_discovery(name):
    dev = devices[name]
    device_info = {
        'identifiers': [f'quido_{name}'],
        'name': dev['display_name'] or name,
        'manufacturer': 'Papouch',
        'model': dev['model'] or 'Quido ETH',
    }
    logging.info(f"[{name}] Publishing MQTT discovery ({dev['input_count']} inputs, {dev['output_count']} outputs)")

    for i in range(1, dev['input_count'] + 1):
        label = dev['input_names'][i - 1] or f'Input {i}'
        mqtt_publish(
            f"homeassistant/binary_sensor/{name}_input_{i}/config",
            json.dumps({
                'name': label,
                'unique_id': f'quido_{name}_input_{i}',
                'state_topic': f'quido/{name}/input_{i}',
                'payload_on': '1',
                'payload_off': '0',
                'device': device_info,
            }),
            retain=True,
        )

    for i in range(1, dev['output_count'] + 1):
        label = dev['output_names'][i - 1] or f'Output {i}'
        mqtt_publish(
            f"homeassistant/switch/{name}_output_{i}/config",
            json.dumps({
                'name': label,
                'unique_id': f'quido_{name}_output_{i}',
                'state_topic': f'quido/{name}/output_{i}',
                'command_topic': f'quido/{name}/set_output_{i}',
                'payload_on': '1',
                'payload_off': '0',
                'device': device_info,
            }),
            retain=True,
        )

    if dev['model']:  # only publish temperature if device info confirms sensor presence
        mqtt_publish(
            f"homeassistant/sensor/{name}_temperature/config",
            json.dumps({
                'name': 'Temperature',
                'unique_id': f'quido_{name}_temperature',
                'state_topic': f'quido/{name}/temperature',
                'unit_of_measurement': '°C',
                'device_class': 'temperature',
                'state_class': 'measurement',
                'device': device_info,
            }),
            retain=True,
        )

def process_bitstring(prefix, device_name, bitstring):
    if not bitstring:
        return
    for idx, bit in enumerate(bitstring, start=1):
        mqtt_publish(f"quido/{device_name}/{prefix}_{idx}", bit, retain=True)

@app.route('/<path:device_path>', methods=['GET'])
def handle_quido(device_path):
    device_name = os.path.basename(device_path.rstrip('/')).lower()
    if device_name not in devices:
        logging.warning(f"Request for unknown device {device_name!r}  path=/{device_path}")
        return jsonify({'error': f'Unknown device: {device_name}'}), 404
    try:
        logging.info(f"[{device_name}] Received update  params={dict(request.args)}")

        process_bitstring('input',  device_name, request.args.get('ins'))
        process_bitstring('output', device_name, request.args.get('outs'))

        if temp := request.args.get('tempV'):
            mqtt_publish(f"quido/{device_name}/temperature", temp, retain=True)

        for param in request.args:
            if match := re.fullmatch(r'cnt(\d+)', param):
                mqtt_publish(
                    f"quido/{device_name}/count_{match.group(1)}",
                    request.args.get(param),
                    retain=True,
                )

        return jsonify({'status': 'success'}), 200

    except Exception as e:
        logging.error(f"[{device_name}] Error handling request: {e}")
        return jsonify({'error': str(e)}), 500

@mqtt.on_connect()
def handle_connect(client, userdata, flags, rc):
    logging.info(f"MQTT connected  rc={rc}  broker={app.config['MQTT_BROKER_URL']}:{app.config['MQTT_BROKER_PORT']}")
    for name, dev in devices.items():
        for i in range(1, dev['output_count'] + 1):
            mqtt_subscribe(f"quido/{name}/set_output_{i}")
        if MQTT_DISCOVERY:
            publish_discovery(name)

@mqtt.on_message()
def handle_mqtt_message(client, userdata, message):
    topic   = message.topic
    payload = message.payload.decode()
    logging.info(f"MQTT message  topic={topic!r}  payload={payload!r}")
    try:
        m = re.fullmatch(r'quido/([^/]+)/set_output_(\d+)', topic)
        if not m:
            return
        device_name = m.group(1)
        output_id   = m.group(2)
        if device_name not in devices:
            logging.warning(f"MQTT message for unknown device {device_name!r}")
            return
        new_state = payload.strip()
        if new_state not in ('0', '1'):
            logging.error(f"[{device_name}] Invalid output state {new_state!r} — expected 0 or 1")
            return
        dev = devices[device_name]
        oid = f"{dev['snmp_oid_base']}.{output_id}"
        logging.info(f"[{device_name}] SNMP set  output={output_id}  state={new_state}  oid={oid}")
        result = subprocess.run(
            ['snmpset', '-v1', '-c', dev['snmp_community'], dev['snmp_host'], oid, 'i', new_state],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            logging.error(f"[{device_name}] SNMP failed for output {output_id}: {result.stderr.strip()}")
        else:
            logging.info(f"[{device_name}] SNMP ok  output={output_id}  result={result.stdout.strip()}")
    except Exception as e:
        logging.error(f"Error handling MQTT message: {e}")

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('FLASK_PORT', 5000)))
