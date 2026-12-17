{# ICAO codes used by ANAC -> IATA codes used by FareWatch, for the watched airports. #}
{% macro airport_codes() %}
    (values ('SBGR','GRU'), ('SBCF','CNF'), ('SBGL','GIG'), ('LPPT','LIS'), ('LEMD','MAD'),
            ('LIRF','FCO'), ('LFPG','CDG'), ('ZSPD','PVG')) as t(icao, iata)
{% endmacro %}
