import os
import sqlite3
import json
from collections import defaultdict
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, send_from_directory

app = Flask(__name__, template_folder='.', static_folder='static')
UPLOAD_FOLDER = 'uploads'
DATABASE = 'syslog.db'

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                service TEXT NOT NULL,
                command TEXT,
                description TEXT,
                duration_hours REAL DEFAULT 0.5,
                screenshots TEXT,
                created_at TEXT NOT NULL
            )
        ''')
        conn.commit()

init_db()

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/')
def index():
    service_filter = request.args.get('service', '')
    query = request.args.get('query', '')
    selected_date = request.args.get('date', '')
    sort_by = request.args.get('sort_by', 'created_at')
    order = request.args.get('order', 'desc')

    conn = get_db()
    
    sql = "SELECT * FROM logs WHERE 1=1"
    params = []

    if service_filter:
        sql += " AND service = ?"
        params.append(service_filter)
    if query:
        sql += " AND (title LIKE ? OR command LIKE ? OR description LIKE ?)"
        params.extend([f'%{query}%', f'%{query}%', f'%{query}%'])
    if selected_date:
        sql += " AND DATE(created_at) = ?"
        params.append(selected_date)

    logs_sort_map = {
        'created_at': 'created_at',
        'service': 'service',
        'title': 'title',
        'total_hours': 'duration_hours'
    }
    log_sort_col = logs_sort_map.get(sort_by, 'created_at')
    sql += f" ORDER BY {log_sort_col} {order.upper()}"
    logs_raw = conn.execute(sql, params).fetchall()

    # Group logs by Service Tag for the collapsible feed view
    grouped_logs = defaultdict(list)
    for log in logs_raw:
        item = dict(log)
        item['screenshots'] = json.loads(item['screenshots']) if item['screenshots'] else []
        grouped_logs[item['service']].append(item)

    services_raw = conn.execute("SELECT DISTINCT service FROM logs ORDER BY service ASC").fetchall()
    services = [s['service'] for s in services_raw]

    activity_sort_map = {
        'created_at': 'latest_timestamp',
        'log_date': 'latest_timestamp',
        'service': 'service',
        'entry_count': 'entry_count',
        'total_hours': 'total_hours'
    }
    table_sort = activity_sort_map.get(sort_by, 'latest_timestamp')
    
    calendar_data = conn.execute(f'''
        SELECT DATE(created_at) as log_date, service, SUM(duration_hours) as total_hours, COUNT(id) as entry_count, MAX(created_at) as latest_timestamp
        FROM logs
        GROUP BY log_date, service
        ORDER BY {table_sort} {order.upper()}
    ''').fetchall()

    date_activity_raw = conn.execute('SELECT DATE(created_at) as log_date, COUNT(id) as count FROM logs GROUP BY log_date').fetchall()
    active_dates = {row['log_date']: row['count'] for row in date_activity_raw}

    has_search = bool(query or service_filter or selected_date)

    return render_template(
        'index.html', 
        grouped_logs=grouped_logs, 
        services=services, 
        current_service=service_filter, 
        query=query, 
        selected_date=selected_date,
        calendar_data=calendar_data,
        active_dates=json.dumps(active_dates),
        sort_by=sort_by,
        order=order,
        has_search=has_search
    )

@app.route('/add', methods=['POST'])
def add_log():
    title = request.form['title']
    service = request.form.get('service_custom') or request.form.get('service_select')
    command = request.form.get('command', '')
    description = request.form.get('description', '')
    duration = float(request.form.get('duration_hours', 0.5))
    
    now = datetime.now()
    precise_timestamp = now.strftime('%Y-%m-%d %H:%M:%S.') + f'{now.microsecond // 1000:03d}'

    filenames = []
    files = request.files.getlist('screenshots')
    for file in files:
        if file and file.filename != '':
            filename = file.filename
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            filenames.append(filename)

    with get_db() as conn:
        conn.execute(
            'INSERT INTO logs (title, service, command, description, duration_hours, screenshots, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (title, service, command, description, duration, json.dumps(filenames), precise_timestamp)
        )
        conn.commit()
    return redirect(url_for('index'))

@app.route('/edit/<int:log_id>', methods=['GET'])
def edit_page(log_id):
    conn = get_db()
    log_raw = conn.execute('SELECT * FROM logs WHERE id = ?', (log_id,)).fetchone()
    if not log_raw:
        return redirect(url_for('index'))
    
    log = dict(log_raw)
    log['screenshots'] = json.loads(log['screenshots']) if log['screenshots'] else []
    
    services_raw = conn.execute("SELECT DISTINCT service FROM logs ORDER BY service ASC").fetchall()
    services = [s['service'] for s in services_raw]
    
    return render_template('edit.html', log=log, services=services)

@app.route('/edit/<int:log_id>', methods=['POST'])
def update_log(log_id):
    title = request.form['title']
    service = request.form.get('service_custom') or request.form.get('service_select')
    command = request.form.get('command', '')
    description = request.form.get('description', '')
    duration = float(request.form.get('duration_hours', 0.5))
    
    conn = get_db()
    existing = conn.execute('SELECT screenshots FROM logs WHERE id = ?', (log_id,)).fetchone()
    existing_shots = json.loads(existing['screenshots']) if existing and existing['screenshots'] else []

    files = request.files.getlist('screenshots')
    for file in files:
        if file and file.filename != '':
            filename = file.filename
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            existing_shots.append(filename)

    with get_db() as conn:
        conn.execute(
            'UPDATE logs SET title = ?, service = ?, command = ?, description = ?, duration_hours = ?, screenshots = ? WHERE id = ?',
            (title, service, command, description, duration, json.dumps(existing_shots), log_id)
        )
        conn.commit()
    return redirect(url_for('index'))

@app.route('/edit/<int:log_id>/delete-image', methods=['POST'])
def delete_image(log_id):
    filename = request.form.get('filename')
    conn = get_db()
    existing = conn.execute('SELECT screenshots FROM logs WHERE id = ?', (log_id,)).fetchone()
    if existing and existing['screenshots']:
        shots = json.loads(existing['screenshots'])
        if filename in shots:
            shots.remove(filename)
            with conn:
                conn.execute('UPDATE logs SET screenshots = ? WHERE id = ?', (json.dumps(shots), log_id))
    return redirect(url_for('edit_page', log_id=log_id))

@app.route('/delete/<int:log_id>', methods=['POST'])
def delete_log(log_id):
    with get_db() as conn:
        conn.execute('DELETE FROM logs WHERE id = ?', (log_id,))
        conn.commit()
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000)
