#!/usr/bin/env python
# -*- coding: utf-8 -*-

#############################################################################################################################################
# Copyright (©) CEREMA/DTerOCC/DT/OSECC  All rights reserved.                                                                               #
#############################################################################################################################################

#############################################################################################################################################
#                                                                                                                                           #
# SCRIPT QUI EXPORTE LES DONNEES BD TOPO MONTEES DANS UNE BASE POSTGRESQL/POSTGIS                                                           #
#                                                                                                                                           #
#############################################################################################################################################

"""
Nom de l'objet : ExportBdTopoFromPostgres.py
Description :
    Objectif : exporter les données BD TOPO montées en base Postgres, à partir d'un fichier d'emprise
    Remarques :
        - les valeurs possibles pour le paramètre "year" sont : 2020 / 2021 / 2022 / 2023 / 2024 / 2025 (de nouveaux millésimes pourront être ajoutés à la demande, mais uniquement des versions 3.X, soit depuis 2019)
        - les valeurs possibles pour le paramètre "zone" sont : "FXX" / "GLP" / "GUF" / "MTQ" / "MYT" / "REU" / "SPM" / "BLM" / "MAF"
            correspondant respectivement à : France Métropolitaine (EPSG 2154) / Guadeloupe (EPSG 5490) / Guyane (EPSG 2972) / Martinique (EPSG 5490) / Mayotte (EPSG 4471) / La Réunion (EPSG 2975) / Saint-Pierre-et-Miquelon (EPSG 4467) / Saint-Barthélemy (EPSG 5490) / Saint-Martin (EPSG 5490)
        - ne gère que les formats SHP et GPKG (fichier unique multi-couches) en sortie (formats de référence IGN) :
            * valeurs possibles pour le paramètre "format_vector" : "ESRI Shapefile" / "GPKG"
            * valeurs possibles pour le paramètre "extension_vector" : ".shp" / ".gpkg"
        - le paramètre "datacart" permet d'exporter le dernier millésime monté dans la base DataCart (v3.5 du 15/06/2026), et devient prioritaire sur le paramètre "year"
    Limites :
        - peut ne pas fonctionner correctement pour des versions de la BD TOPO autres que v3 (surtout en export "ESRI Shapefile") --> lié au paramètre "input_metadata"

-----------------
Outils utilisés :
 - PostgreSQL/PostGIS

------------------------------
Historique des modifications :
 - 29/02/2024 : création
 - 02/05/2024 : ajout des territoires de Saint-Barthélemy et Saint-Martin
 - 04/07/2024 : correspondance automatique des champs SQL -> SHP, à partir d'un fichier métadonnées de l'IGN (paramètre "input_metadata")
 - 16/12/2024 : ajout d'un paramètre "buffer_size" pour exporter les entités dans ce périmètre élargi et non dans le périmètre strict de "input_vector" (utile pour certains cas de figure)
 - 31/01/2025 : ajout de l'export d'un projet carto QGIS de référence de l'IGN pour visualisation des données (uniquement dans le cas d'un export BD TOPO en SHP -> chemins relatifs)
 - 12/02/2025 : ajout d'un paramètre "classes" pour choisir les classes exportés
 - 24/07/2025 : ajout d'un paramètre "year" pour le choix du millésime BD TOPO (et donc, suppression du paramètre "postgis_database_name" qui est géré dans le script) + suppression export projet carto QGIS (MAJ 31/01/2025)
 - 29/10/2025 : export direct des entités intersectées, sans créer de tables temporaires (évite de remplir la BDD en cas de plantage) + gestion des champs SHP en majuscules (référence IGN) + ajout des millésimes 2020 et 2021
 - 25/11/2025 : ajout de la possibilité d'export du dernier millésime depuis DataCart (paramètre -datacart)
 - 23/01/2026 : ajout du millésime 2025 + ajout d'un paramètre "use_bbox" qui permet d'utiliser l'emprise englobante plutôt que la géométrie réelle de l'emprise d'étude + optimisation du code
 - 10/02/2026 : retour en arrière modifs 23/01/2026 + factorisation des deux fonctions BD OSECC / BD DataCart + optimisation du code
 - 10/07/2026 : optimisation pour l'utilisation de l'export depuis DataCart (livraison différente entre Métropole et Outre-Mer) + ajout du millésime 2025
-----------------------
A réfléchir / A faire :
 -
"""

# Import des bibliothèques Python
from __future__ import print_function
import os, argparse
from osgeo import ogr
from Lib_display import *
from Lib_log import timeLine
from Lib_file import removeVectorFile
from Lib_text import readTextFileBySeparator, regExReplace, writeTextFile
from Lib_vector import getProjection, getEmpriseVector, getGeomPolygons, getAttributeNameList, renameFieldsVector
from Lib_postgis import openConnection, executeQuery, closeConnection, exportVectorByOgr2ogr, getAllTables, getAllColumns, getData

# debug = 0 : affichage minimum de commentaires lors de l'execution du script
# debug = 1 : affichage intermédiaire de commentaires lors de l'execution du script
# debug = 2 : affichage supérieur de commentaires lors de l'execution du script etc...
debug = 3

########################################################################
# FONCTION exportBdTopoFromPostgres()                                  #
########################################################################
def exportBdTopoFromPostgres(input_vector, output_directory, buffer_size=0, year=2025, zone="FXX", classes=[], input_metadata="/mnt/Geomatique/REF_DTER_OCC/IGN/BD_TOPO/000_Documentation/BD_TOPO_Classes.csv", datacart=False, format_vector="ESRI Shapefile", extension_vector=".shp", path_time_log="", save_results_intermediate=False):
    """
    # ROLE :
    #     Exporter les classes BD TOPO montées en base Postgres, à partir d'un fichier d'emprise
    #
    # ENTREES DE LA FONCTION :
    #     input_vector : fichier vecteur d'emprise d'étude en entrée
    #     output_directory : répertoire de sortie des fichiers vecteur
    #     buffer_size : taille du tampon (en m) appliqué pour la sélection des entités dans le vecteur d'emprise d'étude en entrée. Par défaut, 0
    #     year : définition du millésime d'étude. Par défaut, 2025
    #     zone : définition du territoire d'étude. Par défaut, FXX
    #     classes : liste des classes précises de la BD TOPO désirées (exemple : ["batiment", "troncon_de_route", "troncon_de_voie_ferree", "equipement_de_transport", "troncon_hydrographique", "surface_hydrographique"]). Par défaut, toutes les classes
    #     input_metadata : fichier de métadonnées BD TOPO faisant la correspondance des noms de champs SQL-SHP
    #     datacart : récupérer le dernier millésime monté dans la BD DataCart. Par défaut : False
    #     format_vector : format des fichiers vecteur. Par défaut : ESRI Shapefile
    #     extension_vector : extension des fichiers vecteur. Par défaut : .shp
    #     path_time_log : fichier log de sortie, par défaut vide (affichage console)
    #     save_results_intermediate : conserver les fichiers temporaires, par défaut = False
    #
    # SORTIES DE LA FONCTION :
    #     N.A.
    """
    if debug >= 3:
        print(bold + green + "Exporter les classes BD TOPO montées en base Postgres, à partir d'un fichier d'emprise - Variables dans la fonction :" + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "input_vector : " + str(input_vector) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "output_directory : " + str(output_directory) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "buffer_size : " + str(buffer_size) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "year : " + str(year) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "classes : " + str(classes) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "input_metadata : " + str(input_metadata) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "datacart : " + str(datacart) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    exportBdTopoFromPostgres() : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)

    # Définition des constantes
    EXTENSION_SQL = ".sql"
    ESRI_SHAPEFILE_DRIVER_NAME, GPKG_DRIVER_NAME = "ESRI Shapefile", "GPKG"
    PUBLIC_SCHEMA_NAME, BD_TOPO_ENCODING = "public", "UTF-8"
    AVAILABLE_YEAR_LIST = [2020, 2021, 2022, 2023, 2024, 2025]
    AVAILABLE_ZONE_LIST = ["FXX", "GLP", "MTQ", "GUF", "REU", "MYT", "SPM", "BLM", "MAF"]
    FXX_CODE = "FXX"
    GET_GEOM_FIELD_SELECT, GET_GEOM_FIELD_FROM, GET_GEOM_FIELD_WHERE_SCHEMA, GET_GEOM_FIELD_WHERE_TABLE = "f_geometry_column", "public.geometry_columns", "f_table_schema", "f_table_name"

    # Gestion des paramètres BD TOPO
    PG_BD_TOPO_DICO = {"FXX":["fxx", "000", "lamb93", 2154],
                       "GLP":["glp", "971", "rgaf09utm20", 5490],
                       "MTQ":["mtq", "972", "rgaf09utm20", 5490],
                       "GUF":["guf", "973", "utm22rgfg95", 2972],
                       "REU":["reu", "974", "rgr92utm40s", 2975],
                       "SPM":["spm", "975", "rgspm06u21", 4467],
                       "MYT":["myt", "976", "rgm04utm38s", 4471],
                       "BLM":["sba" if year <= 2022 else "blm", "977", "rgaf09utm20", 5490],
                       "MAF":["sma" if year <= 2022 else "maf", "978", "rgaf09utm20", 5490]}
    CLASSE_THEME_DICO = {"adresse":"ADRESSES","adresse_ban":"ADRESSES","aerodrome":"TRANSPORT","arrondissement":"ADMINISTRATIF","arrondissement_municipal":"ADMINISTRATIF","bassin_versant_topographique":"HYDROGRAPHIE","batiment":"BATI","batiment_rnb_lien_bdtopo":"BATI","canalisation":"SERVICES_ET_ACTIVITES","canton":"ADMINISTRATIF","cimetiere":"BATI","collectivite_territoriale":"ADMINISTRATIF","commune":"ADMINISTRATIF","commune_associee_ou_deleguee":"ADMINISTRATIF","condominium":"ADMINISTRATIF","construction_lineaire":"BATI","construction_ponctuelle":"BATI","construction_surfacique":"BATI","cours_d_eau":"HYDROGRAPHIE","departement":"ADMINISTRATIF","detail_hydrographique":"HYDROGRAPHIE","detail_orographique":"LIEUX_NOMMES","epci":"ADMINISTRATIF","equipement_de_transport":"TRANSPORT","erp":"SERVICES_ET_ACTIVITES","foret_publique":"ZONES_REGLEMENTEES","haie":"OCCUPATION_DU_SOL","itineraire_autre":"TRANSPORT","lien_adresse_vers_bdtopo":"ADRESSES","lieu_dit_non_habite":"LIEUX_NOMMES","ligne_electrique":"SERVICES_ET_ACTIVITES","ligne_orographique":"BATI","limite_terre_mer":"HYDROGRAPHIE","noeud_hydrographique":"HYDROGRAPHIE","non_communication":"TRANSPORT","parc_ou_reserve":"ZONES_REGLEMENTEES","piste_d_aerodrome":"TRANSPORT","plan_d_eau":"HYDROGRAPHIE","point_d_acces":"TRANSPORT","point_de_repere":"TRANSPORT","point_du_reseau":"TRANSPORT","poste_de_transformation":"SERVICES_ET_ACTIVITES","pylone":"BATI","region":"ADMINISTRATIF","reservoir":"BATI","route_numerotee_ou_nommee":"TRANSPORT","section_de_points_de_repere":"TRANSPORT","surface_hydrographique":"HYDROGRAPHIE","terrain_de_sport":"BATI","toponymie":"LIEUX_NOMMES","toponymie_bati":"BATI","toponymie_hydrographie":"HYDROGRAPHIE","toponymie_lieux_nommes":"LIEUX_NOMMES","toponymie_services_et_activites":"SERVICES_ET_ACTIVITES","toponymie_transport":"TRANSPORT","toponymie_zones_reglementees":"ZONES_REGLEMENTEES","transport_par_cable":"TRANSPORT","troncon_de_route":"TRANSPORT","troncon_de_voie_ferree":"TRANSPORT","troncon_hydrographique":"HYDROGRAPHIE","voie_ferree_nommee":"TRANSPORT","voie_nommee":"ADRESSES","voie_nommee_beta":"TRANSPORT","zone_d_activite_ou_d_interet":"SERVICES_ET_ACTIVITES","zone_d_estran":"OCCUPATION_DU_SOL","zone_d_habitation":"LIEUX_NOMMES","zone_de_vegetation":"OCCUPATION_DU_SOL"}
    if year in [2022, 2023]:
        CLASSE_THEME_DICO.update({"voie_nommee":"TRANSPORT"})

    # Définition des variables
    if datacart:
        postgis_ip_host, postgis_num_port, postgis_user_name, postgis_password = "172.20.220.19", 5432, "consultation", "consultation"
        postgis_database_name, postgis_schema_name = "r_datacart", "r_bdtopo"
        sql_geom_field, shp_geom_field, id_cerema_field = "geom", "GEOM", "id_cerema"
        bd_topo_table_prefix, bd_topo_table_suffix = "n_", "_bdt_"
        bd_topo_version, bd_topo_date = "3-5", "2026-06-15"
    else:
        postgis_ip_host, postgis_num_port, postgis_user_name, postgis_password = "172.22.130.100", 5432, "osecc", "osecc"
        postgis_database_name = "bdtopo_v30_20201215" if year == 2020 else "bdtopo_v30_20211215" if year == 2021 else "bdtopo_v33_20221215" if year == 2022 else "bdtopo_v33_20231215" if year == 2023 else "bdtopo_v34_20241215" if year == 2024 else "bdtopo_v35_20251215"
        postgis_schema_name = PG_BD_TOPO_DICO[zone][0] + "_" + PG_BD_TOPO_DICO[zone][2]
        sql_geom_field, shp_geom_field = "geometrie", "GEOM"
    zone_bis = PG_BD_TOPO_DICO[zone][1]
    rig = PG_BD_TOPO_DICO[zone][2]
    epsg = PG_BD_TOPO_DICO[zone][3]

    connection = openConnection(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)
    available_classes_list = getAllTables(connection, postgis_schema_name, print_result=False)
    closeConnection(connection)
    if datacart:
        available_classes_list = [classe[len(bd_topo_table_prefix):-(len(bd_topo_table_suffix)+3)] for classe in available_classes_list if classe.split("_")[-1] == zone_bis]

    ####################################################################

    if debug >= 2:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + green + "DEBUT DES TRAITEMENTS" + endC)

    # Mise à jour du log
    starting_event = "exportBdTopoFromPostgres() : Début du traitement : "
    timeLine(path_time_log, starting_event)

    # Test existence du fichier vecteur d'entrée
    if not os.path.isfile(input_vector):
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Input vector file {input_vector} not exists!" + endC, file=sys.stderr)
        exit(-1)

    # Définition du format du fichier vecteur d'emprise d'étude en entrée
    format_vector_list = [ogr.GetDriver(i).GetDescription() for i in range(ogr.GetDriverCount())]
    i = 0
    for input_format_vector in format_vector_list:
        driver = ogr.GetDriverByName(input_format_vector)
        data_source_input = driver.Open(input_vector, 0)
        if data_source_input is not None:
            data_source_input.Destroy()
            break
        i += 1
    input_format_vector = format_vector_list[i]

    # Test format vecteur de sortie
    if not format_vector in [ESRI_SHAPEFILE_DRIVER_NAME, GPKG_DRIVER_NAME]:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Vector format {format_vector} is not recognize (must be {ESRI_SHAPEFILE_DRIVER_NAME} or {GPKG_DRIVER_NAME})!" + endC, file=sys.stderr)
        exit(-1)

    # Test millésime d'étude
    if not year in AVAILABLE_YEAR_LIST:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Year {year} is not in the available year ({str(AVAILABLE_YEAR_LIST)})!" + endC, file=sys.stderr)
        exit(-1)

    # Test zone d'étude
    if not zone in AVAILABLE_ZONE_LIST:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Zone {zone} is not in the available zones ({str(AVAILABLE_ZONE_LIST)})!" + endC, file=sys.stderr)
        exit(-1)

    # Test de conformité des classes sélectionnés
    if classes:
        bool_list = [classe in available_classes_list for classe in classes]
        if not all(bool_list):
            print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Classes {[x for x, m in zip(classes, bool_list) if not m]} are not availables!" + endC, file=sys.stderr)
            exit(-1)
    else:
        classes = available_classes_list

    # Test concordance EPSG du fichier vecteur d'entrée et de la base Postgres
    epsg_input_vector, _ = getProjection(input_vector, format_vector=input_format_vector)
    if epsg != epsg_input_vector:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Input vector file EPSG ({epsg_input_vector}) is not corresponding to requested BD TOPO database EPSG ({epsg})!" + endC, file=sys.stderr)
        exit(-1)

    # Récupération de l'emprise d'étude
    xmin, xmax, ymin, ymax = getEmpriseVector(input_vector, format_vector=input_format_vector)
    geometry_list = getGeomPolygons(input_vector, col=None, value=None, format_vector=input_format_vector)
    if len(geometry_list) == 0:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: There are no geometry in the input vector file {input_vector}!" + endC, file=sys.stderr)
        exit(-1)
    elif len(geometry_list) > 1:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: There are more than one geometry in the input vector file {input_vector} ({len(geometry_list)} geometries)!" + endC, file=sys.stderr)
        exit(-1)
    else:
        geometry_roi = geometry_list[0].ExportToWkt()
        if buffer_size > 0:
            geometry_roi = geometry_list[0].Buffer(buffer_size).ExportToWkt()

    # Récupération des métadonnées BD TOPO (correspondance des noms de champs SQL-SHP)
    if not os.path.isfile(input_metadata):
        print(cyan + "exportBdTopoFromPostgres() : " + bold + red + f"Error: Input metadata file {input_metadata} not exists!" + endC, file=sys.stderr)
        exit(-1)
    else:
        metadata_bd_topo = readTextFileBySeparator(input_metadata, ";")

    ####################################################################

    if debug >= 2:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + green + "Début des exports." + endC)

    # Boucle sur les classes à exporter
    idx = 1
    for bd_topo_classe in classes:
        new_bd_topo_classe = bd_topo_classe
        if datacart:
            new_bd_topo_classe = bd_topo_table_prefix + bd_topo_classe + bd_topo_table_suffix + zone_bis
        bd_topo_theme = CLASSE_THEME_DICO[bd_topo_classe]
        if debug >= 3:
            print(cyan + "exportBdTopoFromPostgres() : " + bold + green + f"Traitement de la classe {bd_topo_classe} ({str(idx)}/{str(len(classes))})..." + endC)

        # Construction du nom du fichier de sortie
        if format_vector == GPKG_DRIVER_NAME:
            if not os.path.exists(output_directory):
                os.makedirs(output_directory)
            aoi_name = regExReplace(os.path.basename(os.path.splitext(input_vector)[0]), regex="[a-zA-Z0-9]", regex_replace="")
            if datacart:
                bd_topo_info = f"{aoi_name.upper()}-ED{bd_topo_date}"
            else:
                database_name_split = postgis_database_name.split("_")
                bd_topo_version = f"{database_name_split[1][1]}-{database_name_split[1][2]}"
                bd_topo_info = f"{aoi_name.upper()}-ED{database_name_split[2][:4]}-{database_name_split[2][4:6]}-{database_name_split[2][6:8]}"
            output_basename = f"BDT_{bd_topo_version}_{GPKG_DRIVER_NAME}_{rig.upper()}_{bd_topo_info}"
            output_vector_file = output_directory + os.sep + output_basename.upper() + extension_vector
            output_SQL_file = output_directory + os.sep + output_basename.upper() + "_" + bd_topo_classe + EXTENSION_SQL
        else:
            output_theme_directory = output_directory + os.sep + bd_topo_theme
            if not os.path.exists(output_theme_directory):
                os.makedirs(output_theme_directory)
            output_vector_file = output_theme_directory + os.sep + bd_topo_classe.upper() + extension_vector
            output_SQL_file = output_theme_directory + os.sep + bd_topo_classe.upper() + EXTENSION_SQL

        # Construction de la requête d'export
        connection = openConnection(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)
        data_list = getData(connection, GET_GEOM_FIELD_FROM, GET_GEOM_FIELD_SELECT, condition = f"{GET_GEOM_FIELD_WHERE_SCHEMA} = '{postgis_schema_name}' AND {GET_GEOM_FIELD_WHERE_TABLE} = '{new_bd_topo_classe}'")
        geom_field = data_list[0][0]
        closeConnection(connection)
        select_query = "*"
        if (format_vector == ESRI_SHAPEFILE_DRIVER_NAME and (not datacart or (datacart and zone == FXX_CODE))) or (format_vector == GPKG_DRIVER_NAME and datacart and zone != FXX_CODE):
            connection = openConnection(postgis_database_name, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=postgis_schema_name)
            columns_list = getAllColumns(connection, postgis_schema_name, new_bd_topo_classe, print_result=False)
            closeConnection(connection)
            select_query = ""
            for column in columns_list:
                for text in metadata_bd_topo:
                    if text[0].lower() == bd_topo_classe.lower() and (text[1].lower() == column.lower() or text[2].lower() == column.lower()):
                        if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
                            select_query += f"{text[2]} AS {text[1]}, "
                        elif format_vector == GPKG_DRIVER_NAME:
                            select_query += f"{text[1]} AS {text[2]}, "
            if datacart:
                select_query += f"{id_cerema_field} AS {id_cerema_field}, "
            if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
                select_query += f"{geom_field} AS {shp_geom_field}"
            elif format_vector == GPKG_DRIVER_NAME:
                select_query += f"{geom_field} AS {sql_geom_field}"
        from_query = f"{postgis_schema_name}.{new_bd_topo_classe}"
        where_query = f"{geom_field} && ST_MakeEnvelope({xmin}, {ymin}, {xmax}, {ymax}, {str(epsg)}) AND ST_Intersects({geom_field}, ST_GeomFromText('{geometry_roi}', {str(epsg)}))"
        SQL_query = f"SELECT {select_query} FROM {from_query} WHERE {where_query}"
        writeTextFile(output_SQL_file, SQL_query)

        # Export des entités intersectant la ROI
        ogr2ogr_more_parameters = f"-sql @{output_SQL_file} -overwrite"
        if format_vector == GPKG_DRIVER_NAME:
            ogr2ogr_more_parameters += f" -nln {bd_topo_classe}"
        if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
            ogr2ogr_more_parameters += f" -mapFieldType DateTime=String -lco ENCODING={BD_TOPO_ENCODING}"
        exportVectorByOgr2ogr(postgis_database_name, output_vector_file, new_bd_topo_classe, user_name=postgis_user_name, password=postgis_password, ip_host=postgis_ip_host, num_port=postgis_num_port, schema_name=PUBLIC_SCHEMA_NAME, format_type=format_vector, ogr2ogr_more_parameters=ogr2ogr_more_parameters, print_cmd=False)

        # Finalisation
        data_source = ogr.Open(output_vector_file, 0)
        if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
            layer = data_source.GetLayer(0)
        else:
            layer = data_source.GetLayerByName(bd_topo_classe)
        count_features = layer.GetFeatureCount()
        data_source = None
        if count_features == 0:
            if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
                removeVectorFile(output_vector_file, format_vector=format_vector)
            else:
                data_source = ogr.Open(output_vector_file, update=True)
                data_source.DeleteLayer(bd_topo_classe)
                data_source = None
            print(cyan + "exportBdTopoFromPostgres() : " + bold + yellow + "L'emprise d'étude n'intersecte pas d'entités." + endC)
        else:
            if format_vector == ESRI_SHAPEFILE_DRIVER_NAME:
                attr_names_list = getAttributeNameList(output_vector_file, format_vector=ESRI_SHAPEFILE_DRIVER_NAME)
                new_attr_names_list = [attr_name.upper() for attr_name in attr_names_list]
                renameFieldsVector(output_vector_file, attr_names_list, new_attr_names_list, format_vector=ESRI_SHAPEFILE_DRIVER_NAME)
            count_features = f"{str(count_features)} entité" if count_features == 1 else f"{str(count_features)} entités"
            print(cyan + "exportBdTopoFromPostgres() : " + bold + white + f"L'emprise d'étude intersecte {count_features}." + endC)
        if not save_results_intermediate:
            os.remove(output_SQL_file)

        idx += 1

    if debug >= 2:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + green + "Fin des exports." + endC)

    ####################################################################

    # Mise à jour du log
    ending_event = "exportBdTopoFromPostgres() : Fin du traitement : "
    timeLine(path_time_log, ending_event)

    if debug >= 2:
        print(cyan + "exportBdTopoFromPostgres() : " + bold + green + "FIN DES TRAITEMENTS" + endC)

    return 0

#############################################################################################################################
################################################## Mise en place du parser ##################################################
#############################################################################################################################

def main(gui=False):
    parser = argparse.ArgumentParser(prog = "ExportBdTopoFromPostgres", description = "\
    Exporter les classes BD TOPO montées en base Postgres, à partir d'un fichier d'emprise. \n\
    Exemple 1 (serveur interne OSECC) : python3 -m ExportBdTopoFromPostgres -in /mnt/RAM_disk/emprise_etude.shp \n\
                                                                            -out /mnt/RAM_disk/BD_TOPO \n\
                                                                            -year 2025 \n\
                                                                            -zone FXX \n\
    Exemple 2 (serveur DataCart Cerema) : python3 -m ExportBdTopoFromPostgres -in /mnt/RAM_disk/emprise_etude.shp \n\
                                                                              -out /mnt/RAM_disk/BD_TOPO \n\
                                                                              -zone FXX \n\
                                                                              -datacart")

    parser.add_argument("-in", "--input_vector", default="", type=str, required=True, help="Input vector file.")
    parser.add_argument("-out", "--output_directory", default="", type=str, required=True, help="Output directory.")
    parser.add_argument("-buf", "--buffer_size", default=0, type=float, required=False, help="Buffer size (in meters) applied for feature selection from input vector file. Default: 0")
    parser.add_argument("-year", "--year", choices=[2020, 2021, 2022, 2023, 2024, 2025], default=2025, type=int, required=False, help="Year to be treated to extract BD TOPO. Default: 2025.")
    parser.add_argument("-zone", "--zone", choices=["FXX", "GLP", "MTQ", "GUF", "REU", "MYT", "SPM", "BLM", "MAF"], default="FXX", type=str, required=False, help="Zone to be treated to extract BD TOPO. Default: FXX.")
    parser.add_argument("-classes", "--classes_list", default="", type=str, nargs="+", required=False, help="Classes to extract from the BD TOPO database. Default: all classes.")
    parser.add_argument("-imd", "--input_metadata", default="/mnt/Geomatique/REF_DTER_OCC/IGN/BD_TOPO/000_Documentation/BD_TOPO_Classes.csv", type=str, required=False, help="Input BD TOPO metadata file mapping SQL-SHP fields names.")
    parser.add_argument("-datacart", "--datacart", action="store_true", default=False, required=False, help="Retrieve the latest year of BD TOPO data on DataCart server. Defaut: False")
    parser.add_argument("-vef", "--format_vector", choices=["ESRI Shapefile", "GPKG"], default="ESRI Shapefile", type=str, required=False, help="Format of vector files. Default: ESRI Shapefile.")
    parser.add_argument("-vee", "--extension_vector", choices=[".shp", ".gpkg"], default=".shp", type=str, required=False, help="Extension file for vector files. Default: .shp.")
    parser.add_argument("-log", "--path_time_log", default="", type=str, required=False, help="Option: Name of log. Default, no log file.")
    parser.add_argument("-sav","--save_results_inter", action="store_true", default=False, required=False, help="Save or delete intermediate result after the process. Default, False")
    parser.add_argument("-debug", "--debug", default=3, type=int, required=False, help="Option: Value of level debug trace. Default, 3.")
    args = displayIHM(gui, parser)

    # Récupération du fichier vecteur d'entrée
    if args.input_vector != None:
        input_vector = args.input_vector
        if not os.path.isfile(input_vector):
            raise NameError(cyan + "ExportBdTopoFromPostgres: " + bold + red  + f"File {input_vector} not exists (input_vector)." + endC)

    # Récupération du répertoire de sortie
    if args.output_directory != None:
        output_directory = args.output_directory

    # Récupération des paramètres spécifiques
    if args.buffer_size != None:
        buffer_size = args.buffer_size
    if args.year != None:
        year = args.year
    if args.zone != None:
        zone = args.zone
    if args.classes_list != None:
        classes = args.classes_list
    if args.input_metadata != None:
        input_metadata = args.input_metadata
    if args.datacart != None:
        datacart = args.datacart

    # Récupération des paramètres fichiers
    if args.format_vector != None:
        format_vector = args.format_vector
    if args.extension_vector != None:
        extension_vector = args.extension_vector

    # Récupération des paramètres généraux
    if args.path_time_log != None:
        path_time_log = args.path_time_log
    if args.save_results_inter != None:
        save_results_intermediate = args.save_results_inter
    if args.debug != None:
        global debug
        debug = args.debug

    if debug >= 3:
        print(bold + green + "Exporter les classes BD TOPO montées en base Postgres, à partir d'un fichier d'emprise - Variables dans le parser :" + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "input_vector : " + str(input_vector) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "output_directory : " + str(output_directory) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "buffer_size : " + str(buffer_size) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "year : " + str(year) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "zone : " + str(zone) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "classes : " + str(classes) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "input_metadata : " + str(input_metadata) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "datacart : " + str(datacart) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "format_vector : " + str(format_vector) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "extension_vector : " + str(extension_vector) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "path_time_log : " + str(path_time_log) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "save_results_intermediate : " + str(save_results_intermediate) + endC)
        print(cyan + "    ExportBdTopoFromPostgres : " + endC + "debug : " + str(debug) + endC)

    # EXECUTION DE LA FONCTION
    exportBdTopoFromPostgres(input_vector, output_directory, buffer_size, year, zone, classes, input_metadata, datacart, format_vector, extension_vector, path_time_log, save_results_intermediate)

if __name__ == "__main__":
    main(gui=False)

