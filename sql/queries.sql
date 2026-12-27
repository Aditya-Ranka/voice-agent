-- Tomorrow's schedule by technician (tomorrow in India, whatever the server's time zone).
SELECT t.name AS technician,
       s.slot,
       c.name AS customer,
       v.appliance,
       CASE s.status WHEN 'confirmed' THEN 'SEND'
                     WHEN 'provisional' THEN 'CONFIRM FIRST'
                     ELSE 'DO NOT SEND' END AS action,
       s.status,
       s.reason
FROM schedule s
JOIN technicians t ON t.id = s.technician_id
JOIN visits v ON v.id = s.visit_id
JOIN customers c ON c.id = v.customer_id
WHERE s.visit_date = (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.name, s.slot;
